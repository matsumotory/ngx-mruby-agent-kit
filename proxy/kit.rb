# The shared code of the proxy (nginx.conf runs it once, in the master
# process). What depends on a provider is in providers/: each provider
# module tells an API key from other credentials, names the session of a
# request, and reads the usage of its stream; this file does the rest.
#
# The proxy never keeps or writes a credential: it reads the credential
# headers only to classify them, and the classification (api_key, none,
# oauth, other) is all that reaches the log and the records.
module Kit
  BUDGET = 'agent_kit_budget'
  SESSIONS = 'agent_kit_sessions'
  # Records of a session are kept for 7 days after its last request.
  SESSION_TTL = 7 * 86_400
  # The counters of a day are kept for 2 days.
  DAY_TTL = 2 * 86_400
  # retry-after of a used-up session budget: the session cannot go on, so
  # the agent should not retry it (Claude Code shows the error at once for
  # a value above 60 seconds).
  SESSION_RETRY_AFTER = 86_400
  # /api/summary lists at most this many sessions, the most recent first.
  SUMMARY_SESSIONS = 50
  # A session id is kept when it is 1 to 128 of these characters;
  # otherwise the request counts under the fallback of its provider.
  SESSION_ID = /\A[A-Za-z0-9._:-]{1,128}\z/
  TOKEN_FIELDS = %w[input_tokens output_tokens cache_read_tokens cache_write_tokens].freeze
  # What became of a request. Every request of the API paths counts once in
  # requests and once in one of these. A request refused for its credential
  # (401) counts by the kind that the provider's classify gave: a sign-in,
  # no credential, or a credential that is not an API key of the provider;
  # the user does something different about each.
  OUTCOMES = %w[forwarded refused_sign_in refused_no_key refused_other_credential refused_budget
                refused_request].freeze
  REFUSALS = { 400 => 'refused_request', 429 => 'refused_budget' }.freeze
  CREDENTIAL_REFUSALS = { 'oauth' => 'refused_sign_in', 'none' => 'refused_no_key',
                          'other' => 'refused_other_credential' }.freeze

  module_function

  # Reads the settings from the environment of the master process (the env
  # directives of nginx.conf). An empty or invalid budget means no budget.
  # A control token shorter than 16 characters turns the control endpoints
  # off.
  def configure(env)
    @day_budget = positive_integer(env['AGENT_KIT_BUDGET_DAY_TOKENS'])
    @session_budget = positive_integer(env['AGENT_KIT_BUDGET_SESSION_TOKENS'])
    token = env['AGENT_KIT_CONTROL_TOKEN'].to_s
    @control_token = token.length >= 16 ? token : nil
    Hooks.configure(env)
    Rules.configure(env)
  end

  def positive_integer(value)
    s = value.to_s.strip
    return nil unless s =~ /\A[0-9]{1,15}\z/

    n = s.to_i
    n > 0 ? n : nil
  end

  # The date of today in UTC (YYYY-MM-DD), which the budget of the day uses.
  def today(now = Time.now.utc)
    format('%04d-%02d-%02d', now.year, now.month, now.day)
  end

  # Seconds until the next midnight UTC, when the budget of the day starts
  # again.
  def seconds_to_midnight(now = Time.now.utc)
    86_400 - (now.hour * 3600 + now.min * 60 + now.sec)
  end

  # A request header as one String. Headers_in#[] returns an Array for a
  # header that came more than once; its values are joined with ", ", as
  # HTTP allows for a header whose value is a list.
  def header(headers, name)
    value = headers[name]
    value.is_a?(Array) ? value.map(&:to_s).join(', ') : value.to_s
  end

  # True when the header came more than once.
  def repeated?(headers, name)
    value = headers[name]
    value.is_a?(Array) && value.length > 1
  end

  # True when anthropic-beta has an OAuth capability (a value that starts
  # with "oauth-"), which Claude Code adds when it authenticates with a
  # claude.ai sign-in (Claude Code gateway compatibility guide).
  def oauth_beta?(headers)
    header(headers, 'anthropic-beta').split(',').any? { |value| value.strip.downcase.start_with?('oauth-') }
  end

  # True when the request has the header that Codex sends with a ChatGPT
  # sign-in.
  def chatgpt_account?(headers)
    !header(headers, 'chatgpt-account-id').strip.empty?
  end

  # The Bearer token of an Authorization header, or nil. The scheme is
  # matched without case, as RFC 9110 says.
  def bearer(authorization)
    a = authorization.to_s
    return nil unless a.length > 7 && a[0, 7].downcase == 'bearer '

    t = a[7..-1].strip
    t.empty? ? nil : t
  end

  # The access handler of the API paths of one provider: refuses a request
  # that carries no API key of that provider, then a request over a budget,
  # and otherwise sends it on to the provider unchanged.
  def admit(r, provider)
    v = Nginx::Var.new
    h = r.headers_in
    v.kit_api = provider.api_name(r.uri)
    sid = provider::SESSION_HEADER ? h[provider::SESSION_HEADER] : nil
    sid = "#{provider::NAME}-without-session" unless sid.is_a?(String) && sid =~ SESSION_ID
    v.kit_session = sid
    r.store[:session] = sid
    r.store[:provider] = provider::NAME
    # The model that the path names (the Gemini API's); the stream may name
    # it more exactly.
    if provider.respond_to?(:model_from)
      model = provider.model_from(r.uri)
      r.store[:model] = model if model
    end

    kind = provider.classify(h, r.args.to_s)
    v.kit_credential = kind.to_s
    r.store[:credential] = kind.to_s
    return reject(r, provider, 400, 'the WebSocket transport is not supported by this proxy') unless header(h, 'Upgrade').empty?
    return reject(r, provider, 401, provider.refusal(kind, h)) unless kind == :api_key

    over = over_budget(sid)
    if over
      r.store[:budget] = over[2]
      return reject(r, provider, 429, over[0], over[1])
    end

    r.store[:forwarded] = true
    route(v, provider)
    Nginx.return Nginx::DECLINED
  end

  # GET /v1/models: the provider whose API key the request carries. A key
  # of neither is refused in the error format that its headers point to.
  def admit_models(r)
    h = r.headers_in
    if Anthropic.classify(h) == :api_key
      admit(r, Anthropic)
    elsif OpenAI.classify(h) == :api_key
      admit(r, OpenAI)
    elsif !header(h, 'anthropic-version').empty? || !header(h, 'x-api-key').empty?
      admit(r, Anthropic)
    else
      admit(r, OpenAI)
    end
  end

  # HEAD (or GET) /api/hello, Claude Code's warm-up of its connection: it
  # goes to the Messages API's host without any credential (nginx.conf
  # clears both credential headers), so that no credential, an OAuth token
  # included, is relayed.
  def admit_hello(r)
    v = Nginx::Var.new
    v.kit_api = 'hello'
    v.kit_credential = Anthropic.classify(r.headers_in).to_s
    route(v, Anthropic)
    Nginx.return Nginx::DECLINED
  end

  def route(v, provider)
    v.kit_upstream = v.send(provider::ORIGIN_VARIABLE)
    v.kit_upstream_host = v.send(provider::HOST_VARIABLE)
  end

  # [message, retry-after, which budget] when the session or the day has
  # used up its budget of tokens, or nil.
  def over_budget(sid)
    return nil unless @day_budget || @session_budget

    dict = Nginx::SharedDict[BUDGET]
    if @session_budget && dict.get("session:#{sid}").to_i >= @session_budget
      return ["the token budget of this session (#{@session_budget}) is used up", SESSION_RETRY_AFTER, 'session']
    end
    if @day_budget && dict.get("day:#{today}").to_i >= @day_budget
      return ["the token budget of the day (#{@day_budget}, UTC) is used up", seconds_to_midnight, 'day']
    end

    nil
  end

  # Answers the request itself, with a JSON error body in the format of the
  # provider's API.
  def reject(r, provider, status, message, retry_after = nil)
    r.content_type = 'application/json'
    r.headers_out['retry-after'] = retry_after.to_s if retry_after
    Nginx.rputs JSON.generate(provider.error_body(status, message))
    Nginx.return status
  end

  # The event filter: hands each listed event to the provider, which keeps
  # the usage and the model in the store of the request.
  def read_usage(r, provider)
    provider.read_usage(Nginx::Filter::Event.new, r.store)
  end

  # The log handler: assigns the variables of the log line, charges the
  # tokens of a forwarded request to the budgets, and adds the request to
  # the records of its session and of its day.
  def record(r)
    store = r.store
    sid = store[:session]
    return unless sid

    v = Nginx::Var.new
    tokens = {}
    TOKEN_FIELDS.each do |f|
      n = store[f.to_sym]
      next unless n

      tokens[f] = n.to_i
      v.set("kit_#{f}", n.to_i.to_s)
    end
    v.kit_model = store[:model].to_s if store[:model]
    status = v.status.to_i
    total = tokens.values.inject(0) { |a, b| a + b }
    day = today

    # The budgets first, apart from the records: a full zone of records must
    # not let tokens escape the budget.
    if store[:forwarded] && total > 0
      begin
        budget = Nginx::SharedDict[BUDGET]
        budget.incr("day:#{day}", total, DAY_TTL)
        budget.incr("session:#{sid}", total, SESSION_TTL)
      rescue Nginx::SharedDict::FullError => e
        Nginx.errlogger Nginx::LOG_ERR, "agent kit: the budget dictionary is full: #{e.message}"
      end
    end

    outcome = if store[:forwarded]
                'forwarded'
              elsif status == 401
                CREDENTIAL_REFUSALS[store[:credential].to_s] || 'refused_other_credential'
              else
                REFUSALS[status] || 'refused_request'
              end
    upstream_error = store[:forwarded] && status >= 400
    now = Time.now.to_i
    sessions = Nginx::SharedDict[SESSIONS]
    key = "s:#{sid}:"
    sessions.set("i:#{sid}", now, SESSION_TTL)
    sessions.set("#{key}first", now, SESSION_TTL) unless sessions.get("#{key}first")
    sessions.set("#{key}last", now, SESSION_TTL)
    sessions.set("#{key}provider", store[:provider].to_s, SESSION_TTL)
    sessions.set("#{key}model", store[:model].to_s, SESSION_TTL) if store[:model]
    sessions.set("#{key}status", status, SESSION_TTL)
    [key, "d:#{day}:"].each do |k|
      ttl = k == key ? SESSION_TTL : DAY_TTL
      sessions.incr("#{k}requests", 1, ttl)
      sessions.incr("#{k}#{outcome}", 1, ttl)
      sessions.incr("#{k}upstream_errors", 1, ttl) if upstream_error
      tokens.each { |f, n| sessions.incr("#{k}#{f}", n, ttl) }
    end
    if upstream_error
      sessions.incr("#{key}err:#{status}", 1, SESSION_TTL)
      sessions.set("#{key}error_status", status, SESSION_TTL)
      sessions.set("#{key}error_at", now, SESSION_TTL)
    end
    if outcome == 'refused_budget'
      sessions.set("#{key}stopped_at", now, SESSION_TTL) unless sessions.get("#{key}stopped_at")
      sessions.set("#{key}stopped_last", now, SESSION_TTL)
      sessions.set("#{key}stopped_by", store[:budget].to_s, SESSION_TTL)
    end
  rescue Nginx::SharedDict::FullError => e
    Nginx.errlogger Nginx::LOG_ERR, "agent kit: the records dictionary is full: #{e.message}"
  end

  # GET /api/summary: the day's totals and the most recent sessions, as
  # JSON. The output is bounded: at most SUMMARY_SESSIONS sessions.
  def summary(r)
    sessions = Nginx::SharedDict[SESSIONS]
    budget = Nginx::SharedDict[BUDGET]
    ids = sessions.keys('i:', 1024)
    seen = ids.map { |k| [k[2..-1], sessions.get(k).to_i] }
    seen.sort! { |a, b| b[1] <=> a[1] }
    listed = seen[0, SUMMARY_SESSIONS] || []
    rows = listed.map do |sid, _|
      key = "s:#{sid}:"
      row = { 'id' => sid }
      %w[provider model].each { |f| row[f] = sessions.get("#{key}#{f}") }
      %w[first last status error_status error_at stopped_at stopped_last stopped_by].each do |f|
        row[f] = sessions.get("#{key}#{f}")
      end
      counts(sessions, key, row)
      # The provider's error statuses of the session and how often each came.
      row['errors_by_status'] = {}
      sessions.keys("#{key}err:", 64).each { |k| row['errors_by_status'][k.split(':').last] = sessions.get(k).to_i }
      row['budget_used'] = budget.get("session:#{sid}").to_i
      row
    end
    day = today
    totals = { 'date' => day }
    counts(sessions, "d:#{day}:", totals)
    body = {
      'generated_at' => Time.now.to_i,
      'day' => totals,
      'budgets' => {
        'day_tokens' => @day_budget, 'day_used' => budget.get("day:#{day}").to_i,
        'day_starts_at' => Time.now.to_i + seconds_to_midnight - 86_400,
        'day_resets_at' => Time.now.to_i + seconds_to_midnight, 'session_tokens' => @session_budget
      },
      'sessions' => rows,
      'truncated' => seen.length > SUMMARY_SESSIONS || ids.length >= 1024,
      'telemetry' => Telemetry.summary,
      'antigravity' => Hooks.antigravity_summary,
      'mcp' => MCP.summary
    }
    r.content_type = 'application/json'
    r.headers_out['Cache-Control'] = 'no-store'
    Nginx.rputs JSON.generate(body)
    Nginx.return Nginx::HTTP_OK
  end

  # The counters under prefix into row, with the total of the tokens.
  def counts(dict, prefix, row)
    (['requests', 'upstream_errors'] + OUTCOMES + TOKEN_FIELDS).each { |f| row[f] = dict.get("#{prefix}#{f}").to_i }
    row['total_tokens'] = TOKEN_FIELDS.inject(0) { |sum, f| sum + row[f] }
  end

  # POST /api/reset with the control token: removes every record and every
  # counter of the budgets, of both tracks.
  def reset(r)
    v = Nginx::Var.new
    v.kit_api = 'control'
    return plain_error(r, 405, 'use POST') unless r.method == 'POST'
    return unless control_allowed?(r)

    removed = 0
    [[SESSIONS, ['i:', 's:', 'd:']], [BUDGET, ['day:', 'session:']]].each do |name, prefixes|
      dict = Nginx::SharedDict[name]
      prefixes.each do |prefix|
        loop do
          keys = dict.keys(prefix, 1024)
          break if keys.empty?

          keys.each { |k| removed += 1 if dict.delete(k) }
        end
      end
    end
    removed += Telemetry.reset
    removed += MCP.reset
    r.content_type = 'application/json'
    Nginx.rputs JSON.generate({ 'removed' => removed })
    Nginx.return Nginx::HTTP_OK
  end

  # True when the request carries the control token. Otherwise it answers
  # the request (403 when the control endpoints are off, 401 without the
  # token) and returns false.
  def control_allowed?(r)
    v = Nginx::Var.new
    unless @control_token
      plain_error(r, 403, 'the control endpoints are off: no AGENT_KIT_CONTROL_TOKEN')
      return false
    end

    given = repeated?(r.headers_in, 'Authorization') ? nil : bearer(header(r.headers_in, 'Authorization'))
    unless given && same_string?(given, @control_token)
      v.kit_credential = given ? 'other' : 'none'
      plain_error(r, 401, 'this endpoint needs the control token of the kit')
      return false
    end
    v.kit_credential = 'control_token'
    true
  end

  # Compares two strings in a time that does not depend on where they
  # differ.
  def same_string?(a, b)
    return false unless a.bytesize == b.bytesize

    diff = 0
    a.bytesize.times { |i| diff |= a.getbyte(i) ^ b.getbyte(i) }
    diff == 0
  end

  def plain_error(r, status, message)
    r.content_type = 'application/json'
    Nginx.rputs JSON.generate({ 'error' => message })
    Nginx.return status
  end

  def not_found(r)
    Nginx::Var.new.kit_api = 'none'
    plain_error(r, 404, 'not found: this proxy serves /v1/messages, /v1/responses, /v1/models, ' \
                         '/v1beta/models/<model>:streamGenerateContent, /v1beta/models/<model>:generateContent, ' \
                         '/otlp/v1/logs, /hooks/claude-code, /hooks/codex, /hooks/antigravity, /mcp/<name>, ' \
                         '/api/summary and /')
  end
end
