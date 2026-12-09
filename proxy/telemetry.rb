# The OTLP/HTTP receiver of the subscription track (nginx.conf runs this
# file once, after kit.rb). Claude Code exports its events as OpenTelemetry
# logs (https://code.claude.com/docs/en/monitoring-usage); with
# OTEL_EXPORTER_OTLP_LOGS_PROTOCOL=http/json they arrive here as JSON, at
# POST /otlp/v1/logs.
#
# The receiver reads only the attributes of WANTED from each event and
# counts them per session and per day. It never reads, keeps or shows the
# other attributes: not user.email or the account ids, not a prompt or a
# response, not tool parameters or tool input, even when the agent sends
# them.
module Kit
  module Telemetry
    DICT = 'agent_kit_telemetry'
    # The attributes that the receiver reads. Every other attribute of an
    # event is skipped without being copied.
    WANTED = %w[event.name session.id vcs.repository.name model input_tokens output_tokens cache_read_tokens
                cache_creation_tokens cost_usd cost_usd_micros duration_ms ttft_ms tool_name success decision
                source].freeze
    # The token fields of api_request, and the names under which the kit
    # counts them (the API key track's names, so that both tracks read the
    # same).
    TOKENS = { 'input_tokens' => 'input_tokens', 'output_tokens' => 'output_tokens',
               'cache_read_tokens' => 'cache_read_tokens', 'cache_creation_tokens' => 'cache_write_tokens' }.freeze
    COUNTERS = %w[requests prompts api_errors input_tokens output_tokens cache_read_tokens cache_write_tokens
                  cost_micros api_ms ttft_ms_sum ttft_n tools tool_ms tool_failures rejected denied warned
                  prompts_stopped].freeze
    # A model or tool name is kept as these characters, at most 96 of them;
    # other characters become "_".
    NAME_CHARS = /[^A-Za-z0-9._:@\/+-]/
    SUMMARY_SESSIONS = 50
    # Why the receiver refused an export: the dashboard says what to change.
    REFUSALS = %w[refused_protobuf refused_compressed refused_invalid].freeze
    # The sources of a rejected tool call that the tool_decision event
    # documents (monitoring-usage, "Tool decision event"): config (Claude
    # Code's settings, permission mode or classifier, without a prompt),
    # hook (a PreToolUse or PermissionRequest hook, the kit's own included),
    # user_reject ("No" at a prompt) and user_abort (a prompt dismissed).
    # Another value counts as other.
    REJECT_SOURCES = %w[config hook user_reject user_abort].freeze

    module_function

    def name(value)
      s = value.to_s.gsub(NAME_CHARS, '_')
      s = s[0, 96] if s.length > 96
      s.empty? ? 'unknown' : s
    end

    def int(value)
      case value
      when Integer then value
      when Float then value.round
      when String then value =~ /\A-?[0-9]{1,18}\z/ ? value.to_i : (value =~ /\A-?[0-9.]+(e[0-9+-]+)?\z/i ? value.to_f.round : 0)
      else 0
      end
    end

    # The value of an OTLP AnyValue (JSON mapping of the protobuf message).
    # An intValue may be a string, as the JSON mapping of int64 is.
    def any_value(v)
      return nil unless v.is_a?(Hash)

      %w[stringValue intValue doubleValue boolValue].each { |k| return v[k] if v.key?(k) }
      nil
    end

    # The attributes of WANTED from an OTLP KeyValue list, into out.
    def wanted(list, out)
      return out unless list.is_a?(Array)

      list.each do |kv|
        next unless kv.is_a?(Hash)

        key = kv['key']
        out[key] = any_value(kv['value']) if key.is_a?(String) && WANTED.include?(key)
      end
      out
    end

    # POST /otlp/v1/logs, /otlp/v1/metrics and /otlp/v1/traces. Logs are
    # read; metrics and traces are accepted and not read (the events of the
    # logs carry what the dashboard shows).
    def receive(r)
      v = Nginx::Var.new
      v.kit_api = 'telemetry'
      v.kit_credential = 'none'
      h = r.headers_in
      type = Kit.header(h, 'Content-Type').downcase
      encoding = Kit.header(h, 'Content-Encoding').strip.downcase
      unless encoding.empty? || encoding == 'identity'
        refuse('refused_compressed')
        return answer(r, 415, { 'error' => 'compressed exports are not read; export without compression' })
      end
      unless type.start_with?('application/json')
        refuse('refused_protobuf')
        return answer(r, 415, { 'error' => 'this receiver reads OTLP/HTTP JSON: set OTEL_EXPORTER_OTLP_LOGS_PROTOCOL=http/json' })
      end
      return answer(r, 200, {}) unless r.uri == '/otlp/v1/logs'

      resource_logs = begin
        r.body_json('resourceLogs')
      rescue Nginx::JSONError, ArgumentError, RuntimeError
        refuse('refused_invalid')
        return answer(r, 400, { 'error' => 'the body is not an OTLP/HTTP JSON export of logs' })
      end
      read_logs(resource_logs) if resource_logs.is_a?(Array)
      answer(r, 200, {})
    end

    def answer(r, status, body)
      r.content_type = 'application/json'
      Nginx.rputs JSON.generate(body)
      Nginx.return status
    end

    def refuse(kind)
      dict = Nginx::SharedDict[DICT]
      dict.incr("x:#{kind}", 1, Kit::SESSION_TTL)
      dict.set("x:#{kind}:at", Time.now.to_i, Kit::SESSION_TTL)
    rescue Nginx::SharedDict::FullError
      nil
    end

    def read_logs(resource_logs)
      resource_logs.each do |rl|
        next unless rl.is_a?(Hash)

        resource = wanted(rl['resource'].is_a?(Hash) ? rl['resource']['attributes'] : nil, {})
        scopes = rl['scopeLogs']
        next unless scopes.is_a?(Array)

        scopes.each do |sl|
          records = sl.is_a?(Hash) ? sl['logRecords'] : nil
          next unless records.is_a?(Array)

          records.each do |lr|
            next unless lr.is_a?(Hash)

            attrs = wanted(lr['attributes'], resource.dup)
            event = attrs['event.name']
            if !event.is_a?(String) && lr['body'].is_a?(Hash)
              event = any_value(lr['body'])
            end
            event = event.to_s
            event = event[12..-1] if event.start_with?('claude_code.')
            record(event, attrs)
          end
        end
      end
    end

    # The session id of an event, or the fallback group.
    def session_of(attrs)
      sid = attrs['session.id']
      sid.is_a?(String) && sid =~ Kit::SESSION_ID ? sid : 'claude-code-without-session'
    end

    # Counts one event under its session and its day.
    def record(event, attrs)
      return unless %w[api_request api_error tool_result tool_decision user_prompt].include?(event)

      dict = Nginx::SharedDict[DICT]
      sid = session_of(attrs)
      key = "t:#{sid}:"
      day = Kit.today
      dkey = "td:#{day}:"
      ttl = Kit::SESSION_TTL
      now = Time.now.to_i
      touch(dict, sid, now)
      repo = attrs['vcs.repository.name']
      dict.set("#{key}repo", name(repo), ttl) if repo.is_a?(String) && !repo.empty?
      case event
      when 'api_request'
        tokens = {}
        TOKENS.each { |f, as| tokens[as] = [int(attrs[f]), 0].max }
        micros = attrs.key?('cost_usd_micros') ? int(attrs['cost_usd_micros']) : (attrs['cost_usd'].to_s.to_f * 1_000_000).round
        micros = 0 if micros < 0
        total = tokens.values.inject(0) { |a, b| a + b }
        [key, dkey].each do |k|
          t = k == key ? ttl : Kit::DAY_TTL
          dict.incr("#{k}requests", 1, t)
          tokens.each { |f, n| dict.incr("#{k}#{f}", n, t) }
          dict.incr("#{k}cost_micros", micros, t)
        end
        dict.incr("#{key}api_ms", [int(attrs['duration_ms']), 0].max, ttl)
        if attrs.key?('ttft_ms')
          ttft = [int(attrs['ttft_ms']), 0].max
          dict.incr("#{key}ttft_ms_sum", ttft, ttl)
          dict.incr("#{key}ttft_n", 1, ttl)
          dict.set("#{key}ttft_max", ttft, ttl) if ttft > dict.get("#{key}ttft_max").to_i
        end
        model = name(attrs['model'])
        dict.incr("#{key}m:#{model}", 1, ttl)
        dict.set("#{key}model", model, ttl)
        # The day's totals that the thresholds of the prompts read are in
        # the budget dictionary, which never evicts an entry.
        budget = Nginx::SharedDict[Kit::BUDGET]
        budget.incr("tday:#{day}:tokens", total, Kit::DAY_TTL)
        budget.incr("tday:#{day}:cost_micros", micros, Kit::DAY_TTL)
      when 'api_error'
        dict.incr("#{key}api_errors", 1, ttl)
        dict.incr("#{dkey}api_errors", 1, Kit::DAY_TTL)
      when 'tool_result'
        tool = name(attrs['tool_name'])
        ms = [int(attrs['duration_ms']), 0].max
        failed = attrs['success'].to_s == 'false'
        dict.incr("#{key}tools", 1, ttl)
        dict.incr("#{dkey}tools", 1, Kit::DAY_TTL)
        dict.incr("#{key}tool_ms", ms, ttl)
        dict.incr("#{key}tool:#{tool}:n", 1, ttl)
        dict.incr("#{key}tool:#{tool}:ms", ms, ttl)
        if failed
          dict.incr("#{key}tool_failures", 1, ttl)
          dict.incr("#{key}tool:#{tool}:fail", 1, ttl)
        end
      when 'tool_decision'
        return unless attrs['decision'].to_s == 'reject'

        tool = name(attrs['tool_name'])
        source = REJECT_SOURCES.include?(attrs['source'].to_s) ? attrs['source'].to_s : 'other'
        dict.incr("#{key}rejected", 1, ttl)
        dict.incr("#{key}tool:#{tool}:rej_#{source}", 1, ttl)
        dict.incr("#{key}rej:#{source}", 1, ttl)
      when 'user_prompt'
        dict.incr("#{key}prompts", 1, ttl)
        dict.incr("#{dkey}prompts", 1, Kit::DAY_TTL)
      end
    rescue Nginx::SharedDict::FullError => e
      Nginx.errlogger Nginx::LOG_ERR, "agent kit: the telemetry dictionary is full: #{e.message}"
    end

    # Marks the session as seen now.
    def touch(dict, sid, now)
      key = "t:#{sid}:"
      dict.set("ti:#{sid}", now, Kit::SESSION_TTL)
      dict.set("#{key}first", now, Kit::SESSION_TTL) unless dict.get("#{key}first")
      dict.set("#{key}last", now, Kit::SESSION_TTL)
    end

    # The part of /api/summary of this track.
    def summary
      dict = Nginx::SharedDict[DICT]
      budget = Nginx::SharedDict[Kit::BUDGET]
      ids = dict.keys('ti:', 1024)
      seen = ids.map { |k| [k[3..-1], dict.get(k).to_i] }
      seen.sort! { |a, b| b[1] <=> a[1] }
      rows = (seen[0, SUMMARY_SESSIONS] || []).map { |sid, _| session_row(dict, sid) }
      day = Kit.today
      totals = { 'date' => day }
      %w[requests prompts api_errors tools input_tokens output_tokens cache_read_tokens cache_write_tokens
         cost_micros denied warned prompts_stopped].each { |f| totals[f] = dict.get("td:#{day}:#{f}").to_i }
      totals['total_tokens'] = budget.get("tday:#{day}:tokens").to_i
      totals['threshold_cost_micros'] = budget.get("tday:#{day}:cost_micros").to_i
      refused = {}
      REFUSALS.each do |k|
        n = dict.get("x:#{k}").to_i
        refused[k] = { 'count' => n, 'at' => dict.get("x:#{k}:at") } if n > 0
      end
      {
        'day' => totals,
        'thresholds' => Hooks.thresholds,
        'sessions' => rows,
        'truncated' => seen.length > SUMMARY_SESSIONS || ids.length >= 1024,
        'stopped_calls' => Hooks.recent_denials(dict),
        'rules' => Rules.listing,
        'rule_load_errors' => Rules.load_errors,
        'hook_endpoint' => Hooks.enabled?,
        'refused' => refused
      }
    end

    def session_row(dict, sid)
      key = "t:#{sid}:"
      row = { 'id' => sid }
      %w[first last model repo project].each { |f| row[f] = dict.get("#{key}#{f}") }
      COUNTERS.each { |f| row[f] = dict.get("#{key}#{f}").to_i }
      row['ttft_max'] = dict.get("#{key}ttft_max").to_i
      row['total_tokens'] = %w[input_tokens output_tokens cache_read_tokens cache_write_tokens].inject(0) { |s, f| s + row[f] }
      row['models'] = {}
      dict.keys("#{key}m:", 32).each { |k| row['models'][k[(key.length + 2)..-1]] = dict.get(k).to_i }
      tools = {}
      dict.keys("#{key}tool:", 512).each do |k|
        rest = k[(key.length + 5)..-1]
        cut = rest.rindex(':')
        next unless cut

        t = (tools[rest[0, cut]] ||= tool_counts(rest[0, cut]))
        f = rest[(cut + 1)..-1]
        t[f] = dict.get(k).to_i if t.key?(f)
      end
      # A call that the kit's rules stopped is also a rejection with the
      # source hook in Claude Code's telemetry: those are counted once, as
      # stopped by a rule (denied), and rej_other_hook keeps only the
      # rejections of other hooks.
      tools.each_value { |t| t['rej_other_hook'] = [t['rej_hook'] - t['denied'], 0].max }
      row['tools_by_name'] = tools.values.sort { |a, b| b['n'] <=> a['n'] }
      row['rejected_by'] = {}
      dict.keys("#{key}rej:", 16).each { |k| row['rejected_by'][k[(key.length + 4)..-1]] = dict.get(k).to_i }
      row
    end

    def tool_counts(tool)
      t = { 'name' => tool, 'n' => 0, 'ms' => 0, 'fail' => 0, 'denied' => 0 }
      (REJECT_SOURCES + ['other']).each { |s| t["rej_#{s}"] = 0 }
      t
    end

    # Removes every record of this track, Antigravity CLI's included (POST
    # /api/reset).
    def reset
      removed = 0
      dict = Nginx::SharedDict[DICT]
      %w[ti: t: td: dn: x: ai: a: ad: adn:].each do |prefix|
        loop do
          keys = dict.keys(prefix, 1024)
          break if keys.empty?

          keys.each { |k| removed += 1 if dict.delete(k) }
        end
      end
      budget = Nginx::SharedDict[Kit::BUDGET]
      loop do
        keys = budget.keys('tday:', 1024)
        break if keys.empty?

        keys.each { |k| removed += 1 if budget.delete(k) }
      end
      removed
    end
  end
end
