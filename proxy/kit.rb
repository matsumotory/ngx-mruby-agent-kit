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
  # The counter of a day is kept for 2 days.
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
  # The fields that count, in the order of /api/summary.
  COUNTERS = %w[requests refused errors input_tokens output_tokens cache_read_tokens cache_write_tokens].freeze
  TOKEN_FIELDS = %w[input_tokens output_tokens cache_read_tokens cache_write_tokens].freeze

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
  end

  def positive_integer(value)
    s = value.to_s.strip
    return nil unless s =~ /\A[0-9]{1,15}\z/

    n = s.to_i
    n > 0 ? n : nil
  end

  def day_budget
    @day_budget
  end

  def session_budget
    @session_budget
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
    v.kit_api = provider.api_name(r.uri)
    sid = provider.session_id(r.headers_in)
    sid = "#{provider::NAME}-without-session" unless sid && sid =~ SESSION_ID
    v.kit_session = sid
    r.store[:session] = sid
    r.store[:provider] = provider::NAME

    unless r.headers_in['Upgrade'].to_s.empty?
      v.kit_credential = provider.classify(r.headers_in).to_s
      return reject(r, provider, 400, 'the WebSocket transport is not supported by this proxy')
    end

    kind = provider.classify(r.headers_in)
    v.kit_credential = kind.to_s
    return reject(r, provider, 401, provider.refusal(kind)) unless kind == :api_key

    over = over_budget(sid)
    return reject(r, provider, 429, over[0], over[1]) if over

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
    elsif !h['anthropic-version'].to_s.empty? || !h['x-api-key'].to_s.empty?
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

  # [message, retry-after] when the session or the day has used up its
  # budget of tokens, or nil.
  def over_budget(sid)
    return nil unless @day_budget || @session_budget

    dict = Nginx::SharedDict[BUDGET]
    if @session_budget && dict.get("session:#{sid}").to_i >= @session_budget
      return ["the token budget of this session (#{@session_budget}) is used up", SESSION_RETRY_AFTER]
    end
    if @day_budget && dict.get("day:#{today}").to_i >= @day_budget
      return ["the token budget of the day (#{@day_budget}, UTC) is used up", seconds_to_midnight]
    end

    nil
  end

  # Answers the request itself, with a JSON error body in the format of the
  # provider's API.
  def reject(r, provider, status, message, retry_after = nil)
    r.store[:refused] = true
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

  # The log handler: assigns the variables of the log line, adds the
  # request to the records of its session and charges its tokens to the
  # budgets. A request that the proxy did not send on (a refusal) counts
  # as refused and charges nothing.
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
    sessions = Nginx::SharedDict[SESSIONS]
    now = Time.now.to_i
    key = "s:#{sid}:"
    sessions.set("i:#{sid}", now, SESSION_TTL)
    sessions.set("#{key}first", now, SESSION_TTL) unless sessions.get("#{key}first")
    sessions.set("#{key}last", now, SESSION_TTL)
    sessions.set("#{key}provider", store[:provider].to_s, SESSION_TTL)
    sessions.set("#{key}model", store[:model].to_s, SESSION_TTL) if store[:model]
    sessions.set("#{key}status", status, SESSION_TTL)
    sessions.incr("#{key}requests", 1, SESSION_TTL)
    sessions.incr("#{key}refused", 1, SESSION_TTL) if store[:refused]
    sessions.incr("#{key}errors", 1, SESSION_TTL) if store[:forwarded] && status >= 400
    tokens.each { |f, n| sessions.incr("#{key}#{f}", n, SESSION_TTL) }

    total = tokens.values.inject(0) { |a, b| a + b }
    return unless store[:forwarded] && total > 0

    day = today
    sessions.incr("d:#{day}:requests", 1, DAY_TTL)
    tokens.each { |f, n| sessions.incr("d:#{day}:#{f}", n, DAY_TTL) }
    budget = Nginx::SharedDict[BUDGET]
    budget.incr("day:#{day}", total, DAY_TTL)
    budget.incr("session:#{sid}", total, SESSION_TTL)
  rescue Nginx::SharedDict::FullError => e
    Nginx.errlogger Nginx::LOG_ERR, "agent kit: a shared dictionary is full: #{e.message}"
  end

  # GET /api/summary: the day's totals and the most recent sessions, as
  # JSON. The output is bounded: at most SUMMARY_SESSIONS sessions.
  def summary(r)
    sessions = Nginx::SharedDict[SESSIONS]
    ids = sessions.keys('i:', 1024)
    seen = ids.map { |k| [k[2..-1], sessions.get(k).to_i] }
    seen.sort! { |a, b| b[1] <=> a[1] }
    listed = seen[0, SUMMARY_SESSIONS] || []
    rows = listed.map do |sid, _|
      key = "s:#{sid}:"
      row = { 'id' => sid, 'provider' => sessions.get("#{key}provider"), 'model' => sessions.get("#{key}model"),
              'first_seen' => sessions.get("#{key}first"), 'last_seen' => sessions.get("#{key}last"),
              'last_status' => sessions.get("#{key}status") }
      COUNTERS.each { |f| row[f] = sessions.get("#{key}#{f}").to_i }
      row
    end
    day = today
    totals = { 'date' => day, 'requests' => sessions.get("d:#{day}:requests").to_i }
    TOKEN_FIELDS.each { |f| totals[f] = sessions.get("d:#{day}:#{f}").to_i }
    budget = Nginx::SharedDict[BUDGET]
    body = {
      'generated_at' => Time.now.to_i,
      'day' => totals,
      'budgets' => {
        'day_tokens' => @day_budget, 'day_used' => budget.get("day:#{day}").to_i,
        'session_tokens' => @session_budget
      },
      'sessions' => rows,
      'truncated' => seen.length > SUMMARY_SESSIONS || ids.length >= 1024
    }
    r.content_type = 'application/json'
    r.headers_out['Cache-Control'] = 'no-store'
    Nginx.rputs JSON.generate(body)
    Nginx.return Nginx::HTTP_OK
  end

  # POST /api/reset with the control token: removes every record and every
  # counter of the budgets.
  def reset(r)
    v = Nginx::Var.new
    v.kit_api = 'control'
    return plain_error(r, 405, 'use POST') unless r.method == 'POST'
    return plain_error(r, 403, 'the control endpoints are off: no AGENT_KIT_CONTROL_TOKEN') unless @control_token

    given = bearer(r.headers_in['Authorization'])
    unless given && same_string?(given, @control_token)
      v.kit_credential = given ? 'other' : 'none'
      return plain_error(r, 401, 'this endpoint needs the control token of the kit')
    end

    v.kit_credential = 'control_token'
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
    r.content_type = 'application/json'
    Nginx.rputs JSON.generate({ 'removed' => removed })
    Nginx.return Nginx::HTTP_OK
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
    plain_error(r, 404, 'not found: this proxy serves /v1/messages, /v1/responses, /v1/models, /api/summary and /')
  end
end
