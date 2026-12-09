# Remote MCP servers behind the kit (nginx.conf runs this file once, after
# kit.rb). The agent connects to http://127.0.0.1:<port>/mcp/<name>, and
# the kit relays each request to the URL registered for that name in
# servers.json of the kit's state directory (bin/agent-kit-mcp writes it).
#
# - The request, the agent's token header included, goes to the server as
#   the agent sent it, except Host (the server's) and Accept-Encoding
#   (removed, so that the kit can read a list of tools). The response comes
#   back as it arrives, as JSON or as a stream of events, unchanged. The kit
#   never stores, logs or shows the token.
# - A tools/call of a tool outside the server's allow-list, of a tool whose
#   description or input schema changed since the kit first read it, or of
#   a tool that the kit has not read (unless the server allows that) is
#   answered by the kit with a JSON-RPC error that says why, and does not
#   reach the server.
# - The kit reads each tools/list response to pin the description and the
#   input schema of each tool: an SSE response with the event filter, a
#   JSON response with a Content-Length with the body filter. A JSON
#   response without a Content-Length passes unread (the body filter of the
#   ngx_mruby image does not read it), and its tools stay not pinned.
# - A server that answers 401 with an OAuth challenge (resource_metadata)
#   is marked: the kit relays nothing more to it, because an OAuth token is
#   bound to the server and must not pass through another party.
# - Per server, tool and day it counts the calls, their time and their
#   errors. It never keeps the arguments or the results of a call.
module Kit
  module MCP
    # Records of the calls (counts per day), and the recent stopped calls.
    DICT = 'agent_kit_mcp'
    # The pins, the changes waiting for the user, and the marks of the
    # servers (OAuth, a list that could not be read). Never evicted.
    PINS = 'agent_kit_mcp_pins'
    DIR = '/etc/nginx/kit-mcp'
    NAME = /\A[A-Za-z0-9_-]{1,64}\z/
    URL = %r{\A(https?)://([^/?#\s@]+)(/[^#\s]*)?\z}
    # A pin keeps the text of the description and the schema up to this
    # size, so that the user can see what changed; a longer one keeps its
    # hash only.
    TEXT_MAX = 16_384
    # The code of the error that the kit gives a stopped call: the one that
    # the MCP specification gives a call of an unknown tool.
    STOP_CODE = -32_602
    RECENT_STOPS = 20
    STOP_KINDS = %w[not_allowed changed not_pinned].freeze

    @servers = {}
    @load_errors = []
    @saved = {}

    module_function

    def servers
      @servers
    end

    def load_errors
      @load_errors
    end

    # Reads servers.json and pins.json of DIR (nginx.conf runs this in the
    # master process, while nginx reads its configuration). A server whose
    # entry is not valid is left out, and the reason is shown on the
    # dashboard.
    def load(dir = DIR)
      @servers = {}
      @load_errors = []
      @saved = {}
      data = read_json(dir + '/servers.json')
      if data.is_a?(Hash) && data['servers'].is_a?(Hash)
        data['servers'].each do |name, entry|
          problem = check_entry(name, entry)
          if problem
            @load_errors << "servers.json: #{name.to_s[0, 64]}: #{problem}"
            next
          end
          @servers[name] = parse_entry(entry)
        end
      elsif !data.nil?
        @load_errors << 'servers.json: the file has no object "servers"'
      end
      saved = read_json(dir + '/pins.json')
      @saved = saved if saved.is_a?(Hash)
    end

    def read_json(path)
      return nil unless File.exist?(path)

      JSON.parse(File.open(path) { |io| io.read })
    rescue StandardError => e
      @load_errors << "#{File.basename(path)}: #{e.class}: #{e.message.to_s[0, 200]}"
      nil
    end

    def check_entry(name, entry)
      return 'the name is not 1 to 64 letters, digits, "_" or "-"' unless name.is_a?(String) && name =~ NAME
      return 'the entry is not an object' unless entry.is_a?(Hash)
      return 'url is not an http or https URL without user information' unless entry['url'].is_a?(String) && entry['url'] =~ URL

      allow = entry['allow']
      return 'allow is not a list of tool names' unless allow.nil? || (allow.is_a?(Array) && allow.all? { |t| t.is_a?(String) })

      nil
    end

    def parse_entry(entry)
      m = URL.match(entry['url'])
      scheme = m[1]
      hostport = m[2]
      rest = m[3] || '/'
      host = hostport.start_with?('[') ? hostport[0..(hostport.index(']') || -1)] : hostport.split(':')[0]
      {
        'url' => scheme + '://' + hostport + rest,
        'host' => hostport,
        'sni' => host,
        # What the dashboard shows: no query, which may hold a key.
        'where' => scheme + '://' + hostport + rest.split('?')[0],
        'allow' => entry['allow'],
        'allow_unpinned' => entry['allow_unpinned'] == true
      }
    end

    # mruby_init_worker: puts the pins, the changes and the marks that
    # pins.json kept (bin/agent-kit-mcp save-pins) back into the zone, when
    # the zone does not have them already (after a reload it has them).
    def restore
      dict = Nginx::SharedDict[PINS]
      %w[pins changes marks].each do |group|
        entries = @saved[group]
        next unless entries.is_a?(Hash)

        entries.each do |key, value|
          next unless key.is_a?(String) && value.is_a?(String)
          next unless @servers.key?(key.split(':')[1].to_s)

          dict.set(key, value) unless dict.get(key)
        end
      end
    rescue StandardError => e
      Nginx.errlogger Nginx::LOG_ERR, "agent kit: the saved pins were not restored: #{e.class}"
    end

    # The access handler of /mcp/<name>.
    def admit(r)
      v = Nginx::Var.new
      v.kit_api = 'mcp'
      name = r.uri[5..-1].to_s
      server = @servers[name]
      return answer(r, 404, error_body(nil, -32_601, "no MCP server is registered in the kit as #{name[0, 64]}")) unless server

      v.kit_mcp_server = name
      r.store[:mcp] = name
      route(v, server)
      mark = Nginx::SharedDict[PINS].get("oauth:#{name}")
      if mark
        r.store[:refused] = true
        return answer(r, 403, error_body(nil, -32_600,
                                         "ngx-mruby-agent-kit does not relay requests to #{name}: the server asked for an " \
                                         'OAuth sign-in, and an OAuth token must not pass through another party. Connect ' \
                                         'the agent to the server directly. If the server also takes a token in a header ' \
                                         "and refused yours, renew it, then run agent-kit-mcp forget #{name}."))
      end
      return Nginx.return(Nginx::DECLINED) unless r.method == 'POST'

      msg = read_message(r)
      if msg.is_a?(String)
        r.store[:refused] = true
        return answer(r, 400, error_body(nil, msg == 'batch' ? -32_600 : -32_700, msg == 'batch' ?
          'ngx-mruby-agent-kit does not relay a batch of JSON-RPC messages; send each message in a request of its own' :
          'ngx-mruby-agent-kit could not read the body as one JSON-RPC message, and did not relay it'))
      end

      method, id, tool = msg
      v.kit_mcp_method = method.to_s[0, 64] if method.is_a?(String)
      r.store[:method] = method
      mismatch = header_mismatch(r.headers_in, method, tool)
      if mismatch
        r.store[:refused] = true
        return answer(r, 400, error_body(id, -32_020, mismatch))
      end

      case method
      when 'tools/call'
        tool_name = tool.is_a?(String) ? tool : ''
        v.kit_mcp_tool = Telemetry.name(tool_name)
        r.store[:tool] = tool_name
        kind, reason = check_call(name, server, tool_name)
        return Nginx.return(Nginx::DECLINED) unless kind

        r.store[:stopped] = kind
        remember_stop(name, tool_name, kind, reason)
        answer(r, 200, error_body(id, STOP_CODE, "ngx-mruby-agent-kit stopped this call: #{reason}",
                                  { 'stoppedBy' => 'ngx-mruby-agent-kit', 'reason' => kind }))
      when 'tools/list'
        # The response is read in a location of its own, which has the body
        # filter; the other responses pass without one, so that they are
        # not held until their end.
        Nginx.redirect "/__kit/mcp-list/#{name}"
      else
        Nginx.return Nginx::DECLINED
      end
    end

    # The access handler of the internal location that relays tools/list.
    def admit_list(r)
      v = Nginx::Var.new
      v.kit_api = 'mcp'
      name = r.uri.split('/').last.to_s
      server = @servers[name]
      return answer(r, 404, error_body(nil, -32_601, 'no such server')) unless server

      v.kit_mcp_server = name
      v.kit_mcp_method = 'tools/list'
      r.store[:mcp] = name
      r.store[:method] = 'tools/list'
      r.store[:list] = true
      route(v, server)
      Nginx.return Nginx::DECLINED
    end

    def route(v, server)
      v.kit_mcp_url = server['url']
      v.kit_mcp_host = server['host']
      v.kit_mcp_sni = server['sni']
    end

    # [method, id, params.name] of the body, or 'invalid' or 'batch'.
    def read_message(r)
      first = begin
        r.body_json(0)
      rescue Nginx::JSONError, ArgumentError, RuntimeError, TypeError
        nil
      end
      return 'batch' unless first.nil?

      method = r.body_json('method')
      id = r.body_json('id')
      tool = method == 'tools/call' ? r.body_json('params', 'name') : nil
      [method, id, tool]
    rescue Nginx::JSONError, ArgumentError, RuntimeError, TypeError
      'invalid'
    end

    # The MCP-Method and Mcp-Name headers of the 2026-07-28 revision must
    # say what the body says; the kit decides by the body, and refuses a
    # request whose headers say something else (HeaderMismatch).
    def header_mismatch(h, method, tool)
      hm = Kit.header(h, 'Mcp-Method')
      return "Header mismatch: Mcp-Method #{hm[0, 64]} is not the method of the body" if !hm.empty? && hm != method.to_s

      hn = Kit.header(h, 'Mcp-Name')
      return nil if hn.empty? || method != 'tools/call'

      if hn.start_with?('=?base64?') && hn.end_with?('?=')
        hn = begin
          hn[9..-3].unpack('m')[0].to_s
        rescue StandardError
          nil
        end
      end
      hn == tool ? nil : 'Header mismatch: Mcp-Name is not the name of the tool in the body'
    end

    # [kind, reason] when the kit stops the call, or nil.
    def check_call(name, server, tool)
      shown = Telemetry.name(tool)
      allow = server['allow']
      if allow && !allow.include?(tool)
        return ['not_allowed', "the tool #{shown} is not in the kit's allow-list for the MCP server #{name}. " \
                               'Ask the user to add it if it is needed.']
      end

      dict = Nginx::SharedDict[PINS]
      change = parse(dict.get("chg:#{name}:#{tool}"))
      if change
        return ['changed', "the description or the input schema of #{shown} on #{name} changed since the kit first " \
                           "read it (#{time_text(change['at'])}). It runs again after the user reviews and accepts the " \
                           "change with agent-kit-mcp accept #{name} #{shown}."]
      end
      return nil if dict.get("pin:#{name}:#{tool}") || server['allow_unpinned']

      unread = parse(dict.get("unread:#{name}"))
      why = if unread
              "the last tools/list of #{name} came as #{unread['why']}, which the kit cannot read with its ngx_mruby image"
            else
              "the kit has not read a tools/list of #{name} that names #{shown}"
            end
      ['not_pinned', "#{why}, so it has no pinned description of #{shown}. Reconnect the server in the agent so that it " \
                     "lists the tools again, or the user may allow tools that are not pinned with agent-kit-mcp add " \
                     "#{name} ... --allow-unpinned."]
    end

    def time_text(at)
      t = Time.at(at.to_i).utc
      format('%04d-%02d-%02d %02d:%02d UTC', t.year, t.month, t.day, t.hour, t.min)
    end

    def parse(text)
      return nil unless text.is_a?(String)

      JSON.parse(text)
    rescue StandardError
      nil
    end

    def error_body(id, code, message, data = nil)
      e = { 'code' => code, 'message' => message }
      e['data'] = data if data
      { 'jsonrpc' => '2.0', 'id' => id, 'error' => e }
    end

    def answer(r, status, body)
      r.content_type = 'application/json'
      Nginx.rputs JSON.generate(body)
      Nginx.return status
    end

    def remember_stop(name, tool, kind, reason)
      dict = Nginx::SharedDict[DICT]
      now = Time.now.to_i
      seq = dict.incr('x:stop_seq', 1, Kit::SESSION_TTL)
      entry = { 'at' => now, 'server' => name, 'tool' => Telemetry.name(tool), 'kind' => kind, 'reason' => reason }
      dict.set(format('st:%012d:%012d', now, seq), JSON.generate(entry), Kit::SESSION_TTL)
    rescue Nginx::SharedDict::FullError => e
      Nginx.errlogger Nginx::LOG_ERR, "agent kit: the MCP dictionary is full: #{e.message}"
    end

    # The header filter of both locations: marks a server that asks for an
    # OAuth sign-in, and a list of tools that the kit cannot read.
    def header_filter(r)
      name = r.store[:mcp]
      return unless name

      v = Nginx::Var.new
      h = r.headers_out
      challenge = Kit.header(h, 'WWW-Authenticate')
      if v.status.to_i == 401 && challenge.downcase.include?('resource_metadata')
        mark(name, 'oauth', { 'at' => Time.now.to_i })
        # The agent would start an OAuth sign-in through the kit; the
        # challenge is not passed on, so that no OAuth token is sent here.
        h.delete('WWW-Authenticate')
      end
      return unless r.store[:list]

      type = r.content_type.to_s.downcase
      encoding = Kit.header(h, 'Content-Encoding').strip.downcase
      why = if !encoding.empty? && encoding != 'identity'
              'a compressed response'
            elsif type.start_with?('application/json') && v.sent_http_content_length.to_s.empty?
              'a JSON response without a Content-Length'
            end
      return unless why && v.status.to_i == 200

      r.store[:unread] = true
      mark(name, 'unread', { 'at' => Time.now.to_i, 'why' => why })
    rescue StandardError => e
      Nginx.errlogger Nginx::LOG_ERR, "agent kit: the MCP header filter raised #{e.class}"
    end

    def mark(name, what, value)
      Nginx::SharedDict[PINS].set("#{what}:#{name}", JSON.generate(value))
    rescue Nginx::SharedDict::FullError => e
      Nginx.errlogger Nginx::LOG_ERR, "agent kit: the MCP pins dictionary is full: #{e.message}"
    end

    # The body filter of the tools/list location: reads a JSON response
    # with a Content-Length. It does not change the body.
    def read_list_body(r)
      return if r.store[:unread] || !r.content_type.to_s.downcase.start_with?('application/json')
      return unless Nginx::Var.new.status.to_i == 200

      data = JSON.parse(Nginx::Filter.new.body)
      tools = data.is_a?(Hash) && data['result'].is_a?(Hash) ? data['result']['tools'] : nil
      read_list(r.store[:mcp], tools) if tools.is_a?(Array)
    rescue StandardError => e
      unread(r, "a JSON response that the kit could not read (#{e.class})")
    end

    # The event filter of the tools/list location: reads the response of an
    # SSE stream (events without a name, "message").
    def read_list_event(r)
      tools = Nginx::Filter::Event.new.json('result', 'tools')
      read_list(r.store[:mcp], tools) if tools.is_a?(Array)
    rescue StandardError => e
      unread(r, "an event that the kit could not read (#{e.class})")
    end

    def unread(r, why)
      mark(r.store[:mcp], 'unread', { 'at' => Time.now.to_i, 'why' => why }) if r.store[:mcp]
    end

    # Pins the description and the input schema of each tool the first time
    # the kit reads them, and records a change of them, which stops the
    # calls of that tool until the user accepts it.
    def read_list(name, tools)
      return unless name

      dict = Nginx::SharedDict[PINS]
      now = Time.now.to_i
      tools.each do |t|
        next unless t.is_a?(Hash) && t['name'].is_a?(String) && !t['name'].empty?

        text = canonical({ 'description' => t['description'], 'inputSchema' => t['inputSchema'] })
        seen = { 'h' => Digest::SHA256.hexdigest(text), 'at' => now }
        seen['text'] = text if text.bytesize <= TEXT_MAX
        key = "#{name}:#{t['name']}"
        pin = parse(dict.get("pin:#{key}"))
        if pin.nil?
          dict.set("pin:#{key}", JSON.generate(seen))
        elsif pin['h'] != seen['h']
          change = parse(dict.get("chg:#{key}"))
          dict.set("chg:#{key}", JSON.generate(seen)) unless change && change['h'] == seen['h']
        end
      end
      dict.set("listed:#{name}", now)
      dict.delete("unread:#{name}")
    rescue Nginx::SharedDict::FullError => e
      Nginx.errlogger Nginx::LOG_ERR, "agent kit: the MCP pins dictionary is full: #{e.message}"
    end

    # JSON with the keys of every object in order, so that the same
    # description and schema give the same text whatever the order of their
    # keys.
    def canonical(value)
      case value
      when Hash
        '{' + value.keys.map(&:to_s).sort.map { |k| JSON.generate([k])[1..-2] + ':' + canonical(value[k]) }.join(',') + '}'
      when Array
        '[' + value.map { |x| canonical(x) }.join(',') + ']'
      else
        JSON.generate([value])[1..-2]
      end
    end

    # The log handler of both locations: counts the request per server and
    # day, and a tools/call per tool and day.
    def record(r)
      st = r.store
      name = st[:mcp]
      return unless name

      v = Nginx::Var.new
      status = v.status.to_i
      ms = (v.request_time.to_f * 1000).round
      day = Kit.today
      dict = Nginx::SharedDict[DICT]
      ttl = Kit::DAY_TTL * 4
      skey = "d:#{day}:#{name}:"
      error = !st[:stopped] && (status >= 400 || status == 0)
      dict.incr("#{skey}requests", 1, ttl)
      dict.incr("#{skey}lists", 1, ttl) if st[:list]
      dict.incr("#{skey}errors", 1, ttl) if error
      dict.set("last:#{name}", Time.now.to_i, Kit::SESSION_TTL)
      # A request that the kit refused (a mismatch of the headers, a batch)
      # is not a call.
      return unless st[:method] == 'tools/call' && !st[:refused]

      # The tool's name in a key: without ":", which separates the parts.
      tool = Telemetry.name(st[:tool]).tr(':', '_')
      tkey = "t:#{day}:#{name}:#{tool}:"
      dict.incr("#{skey}calls", 1, ttl)
      dict.incr("#{tkey}n", 1, ttl)
      if st[:stopped]
        dict.incr("#{skey}stopped", 1, ttl)
        dict.incr("#{tkey}stopped", 1, ttl)
        dict.incr("#{tkey}#{st[:stopped]}", 1, ttl)
      else
        dict.incr("#{tkey}ms", ms, ttl)
        dict.set("#{tkey}max", ms, ttl) if ms > dict.get("#{tkey}max").to_i
        dict.incr("#{tkey}errors", 1, ttl) if error
      end
      dict.set("#{tkey}last", Time.now.to_i, ttl)
    rescue Nginx::SharedDict::FullError => e
      Nginx.errlogger Nginx::LOG_ERR, "agent kit: the MCP dictionary is full: #{e.message}"
    end

    # The part of /api/summary about the MCP servers.
    def summary
      pins = Nginx::SharedDict[PINS]
      dict = Nginx::SharedDict[DICT]
      day = Kit.today
      rows = @servers.keys.sort.map do |name|
        s = @servers[name]
        changed = pins.keys("chg:#{name}:", 1024).map do |k|
          c = parse(pins.get(k)) || {}
          { 'tool' => Telemetry.name(k[(name.length + 5)..-1]), 'at' => c['at'] }
        end
        today = {}
        %w[requests lists calls errors stopped].each { |f| today[f] = dict.get("d:#{day}:#{name}:#{f}").to_i }
        {
          'name' => name, 'where' => s['where'], 'allow' => s['allow'], 'allow_unpinned' => s['allow_unpinned'],
          'pinned' => pins.keys("pin:#{name}:", 4096).length,
          'changed' => changed.sort { |a, b| a['tool'] <=> b['tool'] },
          'listed_at' => pins.get("listed:#{name}"),
          'oauth' => parse(pins.get("oauth:#{name}")), 'unread' => parse(pins.get("unread:#{name}")),
          'today' => today, 'last' => dict.get("last:#{name}")
        }
      end
      tools = []
      dict.keys("t:#{day}:", 2048).each do |k|
        next unless k.end_with?(':n')

        _, _, name, tool = k.split(':', 4)
        tool = tool[0..-3]
        base = k[0..-2]
        row = { 'server' => name, 'tool' => tool }
        (%w[n ms max errors stopped last] + STOP_KINDS).each { |f| row[f] = dict.get("#{base}#{f}").to_i }
        tools << row
      end
      stops = dict.keys('st:', 1024).sort.reverse
      {
        'date' => day,
        'servers' => rows,
        'tools' => tools.sort { |a, b| [a['server'], b['n'] * -1, a['tool']] <=> [b['server'], a['n'] * -1, b['tool']] },
        'stopped_calls' => (stops[0, RECENT_STOPS] || []).map { |k| parse(dict.get(k)) }.compact,
        'load_errors' => @load_errors
      }
    end

    # GET /api/mcp/pins with the control token: the pins, the changes and
    # the marks of the registered servers, which bin/agent-kit-mcp saves in
    # pins.json and shows to the user before an accept.
    def export(r)
      v = Nginx::Var.new
      v.kit_api = 'control'
      return unless Kit.control_allowed?(r)

      pins = Nginx::SharedDict[PINS]
      out = { 'pins' => {}, 'changes' => {}, 'marks' => {} }
      @servers.each_key do |name|
        pins.keys("pin:#{name}:", 4096).each { |k| out['pins'][k] = pins.get(k) }
        pins.keys("chg:#{name}:", 4096).each { |k| out['changes'][k] = pins.get(k) }
        %w[oauth unread].each { |m| out['marks']["#{m}:#{name}"] = pins.get("#{m}:#{name}") if pins.get("#{m}:#{name}") }
      end
      answer(r, 200, out)
    end

    # POST /api/mcp/accept with the control token and {"server": ...,
    # "tool": ...}: the changed description becomes the pin, and the calls
    # of the tool go on. Without "tool", every change of the server.
    # POST /api/mcp/forget with {"server": ...}: removes the pins, the
    # changes and the marks of the server, which the next list pins again.
    def control(r)
      v = Nginx::Var.new
      v.kit_api = 'control'
      return answer(r, 405, { 'error' => 'use POST' }) unless r.method == 'POST'
      return unless Kit.control_allowed?(r)

      name, tool = begin
        [r.body_json('server'), r.body_json('tool')]
      rescue Nginx::JSONError, ArgumentError, RuntimeError
        return answer(r, 400, { 'error' => 'the body is a JSON object with "server" and, for accept, "tool"' })
      end
      return answer(r, 404, { 'error' => 'no MCP server is registered under that name' }) unless @servers.key?(name)

      pins = Nginx::SharedDict[PINS]
      done = []
      if r.uri.end_with?('/accept')
        keys = tool.is_a?(String) ? ["chg:#{name}:#{tool}"] : pins.keys("chg:#{name}:", 4096)
        keys.each do |k|
          c = pins.get(k)
          next unless c

          pins.set('pin:' + k[4..-1], c)
          pins.delete(k)
          done << k[(name.length + 5)..-1]
        end
        return answer(r, 200, { 'accepted' => done })
      end
      %w[pin chg].each { |p| pins.keys("#{p}:#{name}:", 4096).each { |k| done << k if pins.delete(k) } }
      %w[oauth unread listed].each { |m| done << m if pins.delete("#{m}:#{name}") }
      answer(r, 200, { 'forgotten' => done.length })
    end

    # Removes the records of the calls (POST /api/reset); the pins stay.
    def reset
      removed = 0
      dict = Nginx::SharedDict[DICT]
      %w[d: t: st: last: x:].each do |prefix|
        loop do
          keys = dict.keys(prefix, 1024)
          break if keys.empty?

          keys.each { |k| removed += 1 if dict.delete(k) }
        end
      end
      removed
    end
  end
end
