# The hook endpoints of the subscription track (nginx.conf runs this file
# once, after kit.rb and rules.rb). The plugins' hooks run
# bin/agent-kit-hook, which posts the hook's JSON input here with the hook
# token and prints the answer.
#
# Claude Code (POST /hooks/claude-code, claude-code/hooks/hooks.json):
# - PreToolUse: the rules in force (rules.rb) may stop the call; the answer
#   is then a "deny" with the rule's reason. Otherwise the answer is {}, and
#   the agent's own permission settings decide.
# - UserPromptSubmit: when the day's work, counted from the telemetry,
#   reaches a threshold that the user set in kit.env, the answer warns the
#   user, or stops the prompt.
#
# Antigravity CLI (POST /hooks/antigravity, hooks.json at the root of the
# repository, which is the plugin's root for Antigravity CLI):
# - PreToolUse: the same rules decide. A stop is answered with
#   {"decision": "deny", "reason": ...}; a call that goes on with
#   {"decision": "allow"}, which defers to the next hook and to the CLI's
#   own permission settings and prompts (the CLI's hooks page). The kit
#   records each call by tool, since Antigravity CLI exports no telemetry
#   that would count them.
#
# The input of a tool call and the text of a prompt are read in memory
# only, by the rules; nothing of them is stored, logged or shown. The kit
# keeps, per session, the working directory that the hook reports (to group
# the sessions by project), the counts, and for a stopped call its time,
# tool, rule and reason.
module Kit
  module Hooks
    RECENT_DENIALS = 20

    module_function

    def configure(env)
      token = env['AGENT_KIT_HOOK_TOKEN'].to_s
      @token = token.length >= 16 ? token : nil
      @warn_tokens = Kit.positive_integer(env['AGENT_KIT_DAY_WARN_TOKENS'])
      @stop_tokens = Kit.positive_integer(env['AGENT_KIT_DAY_STOP_TOKENS'])
      @warn_micros = micros(env['AGENT_KIT_DAY_WARN_COST_USD'])
      @stop_micros = micros(env['AGENT_KIT_DAY_STOP_COST_USD'])
    end

    def enabled?
      !@token.nil?
    end

    # US dollars written with up to 6 decimals ("12", "0.5") as millionths,
    # or nil for an empty or invalid value.
    def micros(value)
      s = value.to_s.strip
      return nil unless s =~ /\A([0-9]{1,9})(\.([0-9]{1,6}))?\z/

      whole = s.split('.')[0].to_i
      frac = s.include?('.') ? s.split('.')[1] : ''
      n = whole * 1_000_000 + (frac + '000000')[0, 6].to_i
      n > 0 ? n : nil
    end

    def thresholds
      { 'warn_tokens' => @warn_tokens, 'stop_tokens' => @stop_tokens, 'warn_cost_micros' => @warn_micros,
        'stop_cost_micros' => @stop_micros }
    end

    # POST /hooks/claude-code and POST /hooks/antigravity.
    def handle(r)
      v = Nginx::Var.new
      v.kit_api = 'hook'
      return answer(r, 403, { 'error' => 'the hook endpoint is off: no AGENT_KIT_HOOK_TOKEN' }) unless @token

      h = r.headers_in
      given = Kit.repeated?(h, 'Authorization') ? nil : Kit.bearer(Kit.header(h, 'Authorization'))
      unless given && Kit.same_string?(given, @token)
        v.kit_credential = given ? 'other' : 'none'
        return answer(r, 401, { 'error' => 'this endpoint needs the hook token of the kit' })
      end
      v.kit_credential = 'hook_token'
      unless Kit.header(h, 'Content-Type').downcase.start_with?('application/json')
        return answer(r, 415, { 'error' => 'the hook input is JSON' })
      end

      return antigravity(r, v) if r.uri == '/hooks/antigravity'

      event, sid, cwd = begin
        [r.body_json('hook_event_name'), r.body_json('session_id'), r.body_json('cwd')]
      rescue Nginx::JSONError, ArgumentError, RuntimeError
        return answer(r, 400, { 'error' => 'the body is not the JSON input of a hook' })
      end
      sid = sid.is_a?(String) && sid =~ Kit::SESSION_ID ? sid : 'claude-code-without-session'
      v.kit_session = sid
      dict = Nginx::SharedDict[Telemetry::DICT]
      begin
        Telemetry.touch(dict, sid, Time.now.to_i)
        dict.set("t:#{sid}:project", cwd[0, 512], Kit::SESSION_TTL) if cwd.is_a?(String) && cwd.start_with?('/')
      rescue Nginx::SharedDict::FullError
        nil
      end

      out = case event
            when 'PreToolUse' then pre_tool_use(r, dict, sid, cwd)
            when 'UserPromptSubmit' then user_prompt_submit(dict, sid)
            else {}
            end
      answer(r, 200, out)
    end

    def answer(r, status, body)
      r.content_type = 'application/json'
      Nginx.rputs JSON.generate(body)
      Nginx.return status
    end

    def pre_tool_use(r, dict, sid, cwd)
      tool, input, scratchpad, server = begin
        [r.body_json('tool_name'), r.body_json('tool_input'), r.body_json('scratchpad_dir'),
         r.body_json('mcp_server', 'name')]
      rescue Nginx::JSONError, ArgumentError, RuntimeError
        return {}
      end
      call = Rules::Call.new(tool, input, cwd, sid, scratchpad, server, 'claude-code')
      hit = Rules.evaluate(call)
      return {} unless hit

      rule, reason = hit
      record_denial(dict, sid, Telemetry.name(call.tool), rule.name, reason)
      { 'hookSpecificOutput' => { 'hookEventName' => 'PreToolUse', 'permissionDecision' => 'deny',
                                  'permissionDecisionReason' => reason } }
    end

    # Counts a stopped call under the session and the day, and keeps it in
    # the list of recent stopped calls. The keys of Claude Code start with t,
    # td and dn; those of Antigravity CLI with a, ad and adn.
    def record_denial(dict, sid, tool, rule, reason, prefix = 't')
      now = Time.now.to_i
      key = "#{prefix}:#{sid}:"
      dict.incr("#{key}denied", 1, Kit::SESSION_TTL)
      dict.incr("#{key}tool:#{tool}:denied", 1, Kit::SESSION_TTL)
      dict.incr("#{prefix}d:#{Kit.today}:denied", 1, Kit::DAY_TTL)
      # The recent stopped calls: the key orders them by time, and by a
      # counter within the same second.
      seq = dict.incr('x:dn_seq', 1, Kit::SESSION_TTL)
      entry = { 'at' => now, 'session' => sid, 'tool' => tool, 'rule' => rule, 'reason' => reason }
      list = prefix == 't' ? 'dn' : "#{prefix}dn"
      dict.set(format('%s:%012d:%012d', list, now, seq), JSON.generate(entry), Kit::SESSION_TTL)
    rescue Nginx::SharedDict::FullError => e
      Nginx.errlogger Nginx::LOG_ERR, "agent kit: the telemetry dictionary is full: #{e.message}"
    end

    def recent_denials(dict, list = 'dn', limit = RECENT_DENIALS)
      keys = dict.keys("#{list}:", 1024).sort.reverse
      (keys[0, limit] || []).map do |k|
        begin
          JSON.parse(dict.get(k).to_s)
        rescue StandardError
          nil
        end
      end.compact
    end

    # --- Antigravity CLI ---

    # The keys of Antigravity CLI's records in the telemetry dictionary.
    AG = 'a'
    # The list of recent stopped calls of Antigravity CLI on the dashboard:
    # the ten newest.
    AG_RECENT = 10

    # The input of Antigravity CLI's hooks is JSON in camelCase: the session
    # is conversationId, the tool call toolCall (id, name, args), and
    # hookEventName names the event (the CLI's hooks page). Only PreToolUse
    # is wired (hooks.json).
    def antigravity(r, v)
      event, sid, cwd = begin
        [r.body_json('hookEventName'), r.body_json('conversationId'), r.body_json('cwd')]
      rescue Nginx::JSONError, ArgumentError, RuntimeError
        return answer(r, 400, { 'error' => 'the body is not the JSON input of a hook' })
      end
      sid = sid.is_a?(String) && sid =~ Kit::SESSION_ID ? sid : 'antigravity-without-session'
      v.kit_session = sid
      return answer(r, 200, {}) unless event == 'PreToolUse'

      tool, input = begin
        [r.body_json('toolCall', 'name'), r.body_json('toolCall', 'args')]
      rescue Nginx::JSONError, ArgumentError, RuntimeError
        [nil, nil]
      end
      name = Telemetry.name(tool)
      dict = Nginx::SharedDict[Telemetry::DICT]
      ag_record_call(dict, sid, cwd, name)
      hit = Rules.evaluate(Rules::Call.new(tool, input, cwd, sid, nil, nil, 'antigravity'))
      return answer(r, 200, { 'decision' => 'allow' }) unless hit

      rule, reason = hit
      record_denial(dict, sid, name, rule.name, reason, AG)
      answer(r, 200, { 'decision' => 'deny', 'reason' => reason })
    end

    def ag_record_call(dict, sid, cwd, tool)
      now = Time.now.to_i
      key = "#{AG}:#{sid}:"
      ttl = Kit::SESSION_TTL
      dict.set("#{AG}i:#{sid}", now, ttl)
      dict.set("#{key}first", now, ttl) unless dict.get("#{key}first")
      dict.set("#{key}last", now, ttl)
      dict.set("#{key}project", cwd[0, 512], ttl) if cwd.is_a?(String) && cwd.start_with?('/')
      dict.incr("#{key}calls", 1, ttl)
      dict.incr("#{key}tool:#{tool}:n", 1, ttl)
      dict.incr("#{AG}d:#{Kit.today}:calls", 1, Kit::DAY_TTL)
    rescue Nginx::SharedDict::FullError => e
      Nginx.errlogger Nginx::LOG_ERR, "agent kit: the telemetry dictionary is full: #{e.message}"
    end

    # The part of /api/summary for Antigravity CLI: the day's calls, the
    # sessions (most recent first, at most Telemetry::SUMMARY_SESSIONS), and
    # the ten newest stopped calls.
    def antigravity_summary
      dict = Nginx::SharedDict[Telemetry::DICT]
      ids = dict.keys("#{AG}i:", 1024)
      seen = ids.map { |k| [k[3..-1], dict.get(k).to_i] }
      seen.sort! { |a, b| b[1] <=> a[1] }
      rows = (seen[0, Telemetry::SUMMARY_SESSIONS] || []).map { |sid, _| ag_row(dict, sid) }
      day = Kit.today
      {
        'day' => { 'date' => day, 'calls' => dict.get("#{AG}d:#{day}:calls").to_i,
                   'denied' => dict.get("#{AG}d:#{day}:denied").to_i },
        'sessions' => rows,
        'truncated' => seen.length > Telemetry::SUMMARY_SESSIONS || ids.length >= 1024,
        'stopped_calls' => recent_denials(dict, "#{AG}dn", AG_RECENT)
      }
    end

    def ag_row(dict, sid)
      key = "#{AG}:#{sid}:"
      row = { 'id' => sid }
      %w[first last project].each { |f| row[f] = dict.get("#{key}#{f}") }
      %w[calls denied].each { |f| row[f] = dict.get("#{key}#{f}").to_i }
      tools = {}
      dict.keys("#{key}tool:", 512).each do |k|
        rest = k[(key.length + 5)..-1]
        cut = rest.rindex(':')
        next unless cut

        t = (tools[rest[0, cut]] ||= { 'name' => rest[0, cut], 'n' => 0, 'denied' => 0 })
        f = rest[(cut + 1)..-1]
        t[f] = dict.get(k).to_i if t.key?(f)
      end
      row['tools_by_name'] = tools.values.sort { |a, b| b['n'] <=> a['n'] }
      row
    end

    # The day's work against the thresholds: a stop blocks the prompt, a
    # warning is shown once per session and day.
    def user_prompt_submit(dict, sid)
      budget = Nginx::SharedDict[Kit::BUDGET]
      day = Kit.today
      tokens = budget.get("tday:#{day}:tokens").to_i
      cost = budget.get("tday:#{day}:cost_micros").to_i
      key = "t:#{sid}:"
      if (@stop_tokens && tokens >= @stop_tokens) || (@stop_micros && cost >= @stop_micros)
        count(dict, key, day, 'prompts_stopped')
        return { 'decision' => 'block', 'reason' => "ngx-mruby-agent-kit stopped this prompt: #{work(tokens, cost)} " \
                 "reached the day's stop threshold that you set in kit.env (#{limits(@stop_tokens, @stop_micros)}). " \
                 'It starts again at midnight UTC; to go on now, raise or clear AGENT_KIT_DAY_STOP_TOKENS or ' \
                 'AGENT_KIT_DAY_STOP_COST_USD and run agent-kit-start.' }
      end
      warned = (@warn_tokens && tokens >= @warn_tokens) || (@warn_micros && cost >= @warn_micros)
      return {} unless warned && dict.get("#{key}warned_day").to_s != day

      dict.set("#{key}warned_day", day, Kit::SESSION_TTL)
      count(dict, key, day, 'warned')
      { 'systemMessage' => "ngx-mruby-agent-kit: #{work(tokens, cost)} reached the day's warning threshold that you " \
                           "set (#{limits(@warn_tokens, @warn_micros)}). This is shown once per session and day." }
    rescue Nginx::SharedDict::FullError
      {}
    end

    def count(dict, key, day, field)
      dict.incr("#{key}#{field}", 1, Kit::SESSION_TTL)
      dict.incr("td:#{day}:#{field}", 1, Kit::DAY_TTL)
    end

    def work(tokens, cost)
      "today's work reported by Claude Code (#{tokens} tokens, an estimated #{dollars(cost)} at list price)"
    end

    def limits(tok, mic)
      parts = []
      parts << "#{tok} tokens" if tok
      parts << "#{dollars(mic)} estimated" if mic
      parts.join(' or ')
    end

    def dollars(micros)
      cents = (micros + 5_000) / 10_000
      format('$%d.%02d', cents / 100, cents % 100)
    end
  end
end
