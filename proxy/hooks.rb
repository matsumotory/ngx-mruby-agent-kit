# The hook endpoints of the subscription track (nginx.conf runs this file
# once, after kit.rb and rules.rb). The hooks of the plugins
# (claude-code/hooks/hooks.json and codex/hooks/hooks.json) run
# bin/agent-kit-hook, which posts the hook's JSON input to
# /hooks/claude-code or /hooks/codex with the hook token and prints the
# answer. Both agents take the same answers (Codex's output schemas in
# codex-rs/hooks/schema/generated/ of openai/codex).
#
# Claude Code and Codex (POST /hooks/claude-code and /hooks/codex):
# - PreToolUse: the rules in force (rules.rb) may stop the call; the answer
#   is then a "deny" with the rule's reason. Otherwise the answer is {}, and
#   the agent's own permission settings decide.
#   JSON allows inputs that the kit cannot read whole (body_json of
#   ngx_mruby: half of a surrogate pair in an escape, a name twice in one
#   object, a string of more than 7 MB). The rules then judge by the fields
#   that it could read. When a rule looked at another one, and none stopped
#   the call, the answer is the status 400: bin/agent-kit-hook does what the
#   user chose for a kit that does not answer. The answer is an error also
#   for an input of which the kit can read nothing: one with arrays or
#   objects nested more than 100 deep (400), or of more than 32 MB (413).
# - UserPromptSubmit: when the day's work that the agent reported in its
#   telemetry reaches a threshold that the user set in kit.env, the answer
#   warns the user, or stops the prompt. Each agent is compared with its
#   own day: the two run on different providers' plans. For Claude Code,
#   the used share of the plan's five-hour or seven-day window, which the
#   status line command of the setup's option sends to
#   /hooks/claude-code/plan-usage, has thresholds of its own.
#
# Antigravity CLI (POST /hooks/antigravity, hooks.json at the root of the
# repository, which is the plugin's root for Antigravity CLI):
# - PreToolUse: the same rules decide. A stop is answered with
#   {"decision": "deny", "reason": ...}; a call that goes on with
#   {"decision": "allow"}, which defers to the next hook and to the CLI's
#   own permission settings and prompts (the CLI's hooks page). An input
#   that cannot be read whole is judged as above. The kit records each call
#   by tool, since Antigravity CLI exports no telemetry that would count
#   them.
#
# The input of a tool call and the text of a prompt are read in memory
# only, by the rules; nothing of them is stored, logged or shown. The kit
# keeps, per session, the working directory that the hook reports (to group
# the sessions by project), the counts, and for a stopped call its time,
# tool, rule and reason.
module Kit
  module Hooks
    RECENT_DENIALS = 20
    AGENT_NAMES = { 'claude-code' => 'Claude Code', 'codex' => 'Codex' }.freeze
    # The windows of Claude Code's plan usage (the status line's
    # rate_limits), with the words that the answers and the dashboard use.
    PLAN_WINDOWS = { 'five_hour' => 'five-hour', 'seven_day' => 'seven-day' }.freeze
    # What read gives for a value that the kit cannot read (nil is a value
    # that is not there, or null).
    UNREAD = Object.new
    NOT_READ = 'the body is not the JSON input of a hook, or it is nested too deep for the kit to read'
    UNJUDGED = { 'error' => 'the kit could not read the part of the input that a rule looks at' }.freeze

    module_function

    def configure(env)
      token = env['AGENT_KIT_HOOK_TOKEN'].to_s
      @token = token.length >= 16 ? token : nil
      @warn_tokens = Kit.positive_integer(env['AGENT_KIT_DAY_WARN_TOKENS'])
      @stop_tokens = Kit.positive_integer(env['AGENT_KIT_DAY_STOP_TOKENS'])
      @warn_micros = micros(env['AGENT_KIT_DAY_WARN_COST_USD'])
      @stop_micros = micros(env['AGENT_KIT_DAY_STOP_COST_USD'])
      @plan_warn = percent(env['AGENT_KIT_PLAN_WARN_PERCENT'])
      @plan_stop = percent(env['AGENT_KIT_PLAN_STOP_PERCENT'])
    end

    # A percentage from 1 to 100, written as a whole number, or nil.
    def percent(value)
      s = value.to_s.strip
      return nil unless s =~ /\A[0-9]{1,3}\z/

      n = s.to_i
      n >= 1 && n <= 100 ? n : nil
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
        'stop_cost_micros' => @stop_micros, 'plan_warn_percent' => @plan_warn, 'plan_stop_percent' => @plan_stop }
    end

    # True when the request carries the hook token, and JSON. Otherwise it
    # answers the request and returns false.
    def admitted?(r, v)
      unless @token
        answer(r, 403, { 'error' => 'the hook endpoint is off: no AGENT_KIT_HOOK_TOKEN' })
        return false
      end
      h = r.headers_in
      given = Kit.repeated?(h, 'Authorization') ? nil : Kit.bearer(Kit.header(h, 'Authorization'))
      unless given && Kit.same_string?(given, @token)
        v.kit_credential = given ? 'other' : 'none'
        answer(r, 401, { 'error' => 'this endpoint needs the hook token of the kit' })
        return false
      end
      v.kit_credential = 'hook_token'
      unless Kit.header(h, 'Content-Type').downcase.start_with?('application/json')
        answer(r, 415, { 'error' => 'the hook input is JSON' })
        return false
      end
      true
    end

    # The value of the body at path, or UNREAD.
    def read(r, *path)
      r.body_json(*path)
    rescue Nginx::JSONError, ArgumentError, RuntimeError
      UNREAD
    end

    # The value at path, or nil when it is not there or cannot be read; name
    # goes into unread then (Rules::Call says what it does with it).
    def read_or_note(r, unread, name, *path)
      value = read(r, *path)
      return value unless value.equal?(UNREAD)

      unread << name
      nil
    end

    # The input of the tool at path: whole, or the fields that the rules name,
    # those of them that can be read.
    def read_input(r, unread, *path)
      whole = read_or_note(r, unread, 'input', *path)
      return whole unless unread.include?('input')

      input = {}
      Rules::Call::FIELDS.each do |name|
        value = read_or_note(r, unread, name, *path, name)
        input[name] = value unless value.nil?
      end
      input
    end

    # Counts, in the agent's day, a call whose input the kit could not read
    # whole, and whether a rule could not judge it.
    def record_unread(dict, day, unjudged)
      dict.incr("#{day}input_unread", 1, Kit::DAY_TTL)
      return unless unjudged

      dict.incr("#{day}input_unjudged", 1, Kit::DAY_TTL)
      dict.set("#{day}input_unjudged_at", Time.now.to_i, Kit::DAY_TTL)
    rescue Nginx::SharedDict::FullError
      nil
    end

    # Answers an input of which the kit can read nothing with an error, and
    # counts it as a call that no rule could judge.
    def unreadable(r, agent, status, reason)
      day = agent == 'antigravity' ? "#{AG}d:#{Kit.today}:" : Telemetry.day_prefix(agent, Kit.today)
      record_unread(Nginx::SharedDict[Telemetry::DICT], day, true)
      answer(r, status, { 'error' => reason })
    end

    # The agent of a hook's path: "claude-code", "codex" or "antigravity".
    def agent_of(r)
      r.uri.split('/').last
    end

    # A hook's input over client_max_body_size, which nginx does not read.
    def too_large(r)
      v = Nginx::Var.new
      v.kit_api = 'hook'
      return unless admitted?(r, v)

      unreadable(r, agent_of(r), 413, 'the input of the hook is larger than the kit reads')
    end

    # POST /hooks/claude-code, /hooks/codex and /hooks/antigravity.
    def handle(r)
      v = Nginx::Var.new
      v.kit_api = 'hook'
      agent = agent_of(r)
      return unless admitted?(r, v)
      return antigravity(r, v) if agent == 'antigravity'

      event = read(r, 'hook_event_name')
      return unreadable(r, agent, 400, NOT_READ) if event.equal?(UNREAD)

      unread = []
      sid = read_or_note(r, [], 'session_id', 'session_id')
      cwd = read_or_note(r, unread, 'cwd', 'cwd')
      sid = sid.is_a?(String) && sid =~ Kit::SESSION_ID ? sid : "#{agent}-without-session"
      v.kit_session = sid
      dict = Nginx::SharedDict[Telemetry::DICT]
      begin
        Telemetry.touch(dict, sid, Time.now.to_i)
        dict.set("t:#{sid}:agent", agent, Kit::SESSION_TTL)
        dict.set("t:#{sid}:project", cwd[0, 512], Kit::SESSION_TTL) if cwd.is_a?(String) && cwd.start_with?('/')
      rescue Nginx::SharedDict::FullError
        nil
      end

      out = case event
            when 'PreToolUse' then pre_tool_use(r, dict, sid, cwd, agent, unread)
            when 'UserPromptSubmit' then user_prompt_submit(dict, sid, agent)
            else {}
            end
      answer(r, out.equal?(UNJUDGED) ? 400 : 200, out)
    end

    # POST /hooks/claude-code/plan-usage: the plan usage that Claude Code
    # passed to the status line command (rate_limits.five_hour and
    # rate_limits.seven_day, each with used_percentage from 0 to 100 and
    # resets_at in Unix seconds), which the command of the setup's option
    # sends here with the hook token. The usage belongs to the account, not
    # to a session, so the last report is kept. A window that is missing,
    # or whose values are not numbers in their range, is left as it was.
    def plan_usage(r)
      v = Nginx::Var.new
      v.kit_api = 'plan-usage'
      return unless admitted?(r, v)

      limits = begin
        r.body_json('rate_limits')
      rescue Nginx::JSONError, ArgumentError, RuntimeError
        return answer(r, 400, { 'error' => 'the body is not JSON with rate_limits' })
      end
      return answer(r, 400, { 'error' => 'the body has no rate_limits object' }) unless limits.is_a?(Hash)

      now = Time.now.to_i
      budget = Nginx::SharedDict[Kit::BUDGET]
      kept = 0
      PLAN_WINDOWS.each_key do |w|
        win = limits[w]
        next unless win.is_a?(Hash)

        used = win['used_percentage']
        resets = win['resets_at']
        next unless (used.is_a?(Integer) || used.is_a?(Float)) && used >= 0 && used <= 1000
        next unless resets.is_a?(Integer) || resets.is_a?(Float)

        resets = resets.to_i
        next unless resets > now - 86_400 && resets < now + 8 * 86_400

        ttl = [resets - now, 0].max + 86_400
        # Hundredths of a percent, so that 23.5 stays 23.5.
        budget.set("plan:#{w}:used", (used * 100).round, ttl)
        budget.set("plan:#{w}:resets_at", resets, ttl)
        budget.set("plan:#{w}:at", now, ttl)
        kept += 1
      end
      answer(r, 200, { 'kept' => kept })
    rescue Nginx::SharedDict::FullError
      answer(r, 200, { 'kept' => 0 })
    end

    # The windows whose last report has not reached its reset time: Claude
    # Code drops a window once its resets_at passes, and so does the kit.
    def plan_windows(now = Time.now.to_i)
      budget = Nginx::SharedDict[Kit::BUDGET]
      out = {}
      PLAN_WINDOWS.each_key do |w|
        resets = budget.get("plan:#{w}:resets_at")
        next unless resets && resets.to_i > now

        out[w] = { 'used_hundredths' => budget.get("plan:#{w}:used").to_i, 'resets_at' => resets.to_i,
                   'reported_at' => budget.get("plan:#{w}:at").to_i }
      end
      out
    end

    def plan_usage_summary
      plan_windows.map do |w, x|
        { 'window' => w, 'used_percentage' => x['used_hundredths'] / 100.0, 'resets_at' => x['resets_at'],
          'reported_at' => x['reported_at'] }
      end
    end

    def answer(r, status, body)
      r.content_type = 'application/json'
      Nginx.rputs JSON.generate(body)
      Nginx.return status
    end

    # unread names what could not be read so far.
    def pre_tool_use(r, dict, sid, cwd, agent, unread)
      day = Telemetry.day_prefix(agent, Kit.today)
      tool = read(r, 'tool_name')
      if tool.equal?(UNREAD)
        record_unread(dict, day, true)
        return UNJUDGED
      end
      input = read_input(r, unread, 'tool_input')
      scratchpad = read_or_note(r, unread, 'scratchpad', 'scratchpad_dir')
      server = read_or_note(r, unread, 'mcp_server', 'mcp_server', 'name')
      call = Rules::Call.new(tool, input, cwd, sid, scratchpad, server, agent, unread)
      hit = Rules.evaluate(call)
      unjudged = !hit && call.missed?
      record_unread(dict, day, unjudged) unless unread.empty?
      return UNJUDGED if unjudged
      return {} unless hit

      rule, reason = hit
      record_denial(dict, sid, Telemetry.name(call.tool), rule.name, reason, agent)
      { 'hookSpecificOutput' => { 'hookEventName' => 'PreToolUse', 'permissionDecision' => 'deny',
                                  'permissionDecisionReason' => reason } }
    end

    # Counts a stopped call under the session and the day, and keeps it in
    # the list of recent stopped calls. Claude Code's and Codex's sessions
    # are under t, their days under td (Codex's under td:codex) and their
    # list under dn, with the agent in each entry; Antigravity CLI's are
    # under a, ad and adn.
    def record_denial(dict, sid, tool, rule, reason, agent)
      now = Time.now.to_i
      ag = agent == 'antigravity'
      key = ag ? "#{AG}:#{sid}:" : "t:#{sid}:"
      dict.incr("#{key}denied", 1, Kit::SESSION_TTL)
      dict.incr("#{key}tool:#{tool}:denied", 1, Kit::SESSION_TTL)
      day = ag ? "#{AG}d:#{Kit.today}:" : Telemetry.day_prefix(agent, Kit.today)
      dict.incr("#{day}denied", 1, Kit::DAY_TTL)
      # The recent stopped calls: the key orders them by time, and by a
      # counter within the same second.
      seq = dict.incr('x:dn_seq', 1, Kit::SESSION_TTL)
      entry = { 'at' => now, 'session' => sid, 'tool' => tool, 'rule' => rule, 'reason' => reason }
      entry['agent'] = agent unless ag
      list = ag ? "#{AG}dn" : 'dn'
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
    # The input of Antigravity CLI's hooks is JSON in camelCase: the session
    # is conversationId, the tool call toolCall (id, name, args), and
    # hookEventName names the event (the CLI's hooks page). Only PreToolUse
    # is wired (hooks.json).
    def antigravity(r, v)
      event = read(r, 'hookEventName')
      return unreadable(r, 'antigravity', 400, NOT_READ) if event.equal?(UNREAD)

      unread = []
      sid = read_or_note(r, [], 'conversationId', 'conversationId')
      cwd = read_or_note(r, unread, 'cwd', 'cwd')
      sid = sid.is_a?(String) && sid =~ Kit::SESSION_ID ? sid : 'antigravity-without-session'
      v.kit_session = sid
      return answer(r, 200, {}) unless event == 'PreToolUse'

      tool = read(r, 'toolCall', 'name')
      named = !tool.equal?(UNREAD)
      name = Telemetry.name(named ? tool : nil)
      dict = Nginx::SharedDict[Telemetry::DICT]
      ag_record_call(dict, sid, cwd, name)
      day = "#{AG}d:#{Kit.today}:"
      unless named
        record_unread(dict, day, true)
        return answer(r, 400, UNJUDGED)
      end
      input = read_input(r, unread, 'toolCall', 'args')
      call = Rules::Call.new(tool, input, cwd, sid, nil, nil, 'antigravity', unread)
      hit = Rules.evaluate(call)
      unjudged = !hit && call.missed?
      record_unread(dict, day, unjudged) unless unread.empty?
      return answer(r, 400, UNJUDGED) if unjudged
      return answer(r, 200, { 'decision' => 'allow' }) unless hit

      rule, reason = hit
      record_denial(dict, sid, name, rule.name, reason, 'antigravity')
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
    # the RECENT_DENIALS newest stopped calls, as for Claude Code's list; the
    # dashboard shows the ten newest of them.
    def antigravity_summary
      dict = Nginx::SharedDict[Telemetry::DICT]
      ids = dict.keys("#{AG}i:", 1024)
      seen = ids.map { |k| [k[3..-1], dict.get(k).to_i] }
      seen.sort! { |a, b| b[1] <=> a[1] }
      rows = (seen[0, Telemetry::SUMMARY_SESSIONS] || []).map { |sid, _| ag_row(dict, sid) }
      day = Kit.today
      {
        'day' => { 'date' => day, 'calls' => dict.get("#{AG}d:#{day}:calls").to_i,
                   'denied' => dict.get("#{AG}d:#{day}:denied").to_i,
                   'input_unread' => dict.get("#{AG}d:#{day}:input_unread").to_i,
                   'input_unjudged' => dict.get("#{AG}d:#{day}:input_unjudged").to_i,
                   'input_unjudged_at' => dict.get("#{AG}d:#{day}:input_unjudged_at") },
        'sessions' => rows,
        'truncated' => seen.length > Telemetry::SUMMARY_SESSIONS || ids.length >= 1024,
        'stopped_calls' => recent_denials(dict, "#{AG}dn")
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

    # The day's work of the agent against the thresholds, then, for Claude
    # Code, the plan usage: a stop blocks the prompt, a warning is shown
    # once per session and day (once per session and window for the plan).
    def user_prompt_submit(dict, sid, agent)
      budget = Nginx::SharedDict[Kit::BUDGET]
      day = Kit.today
      prefix = Telemetry.threshold_prefix(agent, day)
      tokens = budget.get("#{prefix}tokens").to_i
      cost = budget.get("#{prefix}cost_micros").to_i
      key = "t:#{sid}:"
      who = AGENT_NAMES[agent]
      if (@stop_tokens && tokens >= @stop_tokens) || (@stop_micros && cost >= @stop_micros)
        count(dict, key, day, agent, 'prompts_stopped')
        return { 'decision' => 'block', 'reason' => "ngx-mruby-agent-kit stopped this prompt: #{work(who, tokens, cost)} " \
                 "reached the day's stop threshold that you set in kit.env (#{limits(@stop_tokens, @stop_micros)}). " \
                 'It starts again at midnight UTC; to go on now, raise or clear AGENT_KIT_DAY_STOP_TOKENS or ' \
                 'AGENT_KIT_DAY_STOP_COST_USD and run agent-kit-start.' }
      end
      plan = agent == 'claude-code' ? plan_check(dict, key, day) : nil
      return plan if plan && plan['decision']

      warned = (@warn_tokens && tokens >= @warn_tokens) || (@warn_micros && cost >= @warn_micros)
      if warned && dict.get("#{key}warned_day").to_s != day
        dict.set("#{key}warned_day", day, Kit::SESSION_TTL)
        count(dict, key, day, agent, 'warned')
        message = "ngx-mruby-agent-kit: #{work(who, tokens, cost)} reached the day's warning threshold that you " \
                  "set (#{limits(@warn_tokens, @warn_micros)}). This is shown once per session and day."
        message += " #{plan['systemMessage'].sub('ngx-mruby-agent-kit: ', '')}" if plan
        return { 'systemMessage' => message }
      end
      plan || {}
    rescue Nginx::SharedDict::FullError
      {}
    end

    # The plan usage against its thresholds: a block when a window reached
    # the stop threshold, a warning once per session and window, or nil.
    def plan_check(dict, key, day)
      return nil unless @plan_warn || @plan_stop

      windows = plan_windows
      if @plan_stop
        windows.each do |w, x|
          next unless x['used_hundredths'] >= @plan_stop * 100

          count(dict, key, day, 'claude-code', 'plan_stopped')
          return { 'decision' => 'block', 'reason' => "ngx-mruby-agent-kit stopped this prompt: the #{PLAN_WINDOWS[w]} " \
                   "window of your plan is #{percent_text(x['used_hundredths'])} used, at or above the stop threshold of " \
                   "#{@plan_stop}% that you set in kit.env (AGENT_KIT_PLAN_STOP_PERCENT). The window resets at " \
                   "#{utc(x['resets_at'])}; to go on now, raise or clear AGENT_KIT_PLAN_STOP_PERCENT and run " \
                   'agent-kit-start.' }
        end
      end
      return nil unless @plan_warn

      windows.each do |w, x|
        next unless x['used_hundredths'] >= @plan_warn * 100

        mark = "#{key}plan_warned:#{w}"
        next if dict.get(mark).to_i == x['resets_at']

        dict.set(mark, x['resets_at'], Kit::SESSION_TTL)
        count(dict, key, day, 'claude-code', 'plan_warned')
        return { 'systemMessage' => "ngx-mruby-agent-kit: the #{PLAN_WINDOWS[w]} window of your plan is " \
                                   "#{percent_text(x['used_hundredths'])} used, at or above the warning threshold of " \
                                   "#{@plan_warn}% that you set. It resets at #{utc(x['resets_at'])}. This is shown " \
                                   'once per session and window.' }
      end
      nil
    end

    def percent_text(hundredths)
      hundredths % 100 == 0 ? "#{hundredths / 100}%" : format('%d.%02d%%', hundredths / 100, hundredths % 100).sub(/0%\z/, '%')
    end

    def utc(seconds)
      t = Time.at(seconds).utc
      format('%04d-%02d-%02d %02d:%02d UTC', t.year, t.month, t.day, t.hour, t.min)
    end

    def count(dict, key, day, agent, field)
      dict.incr("#{key}#{field}", 1, Kit::SESSION_TTL)
      dict.incr("#{Telemetry.day_prefix(agent, day)}#{field}", 1, Kit::DAY_TTL)
    end

    def work(who, tokens, cost)
      priced = who == 'Codex' ? 'as Codex reported it' : 'at list price'
      "today's work reported by #{who} (#{tokens} tokens, an estimated #{dollars(cost)} #{priced})"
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
