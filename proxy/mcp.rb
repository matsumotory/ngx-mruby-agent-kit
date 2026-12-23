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
# - Only the responses that an MCP server gives pass on: JSON, an event
#   stream (the one form for a GET), the plain text of an error, and the
#   status of an answer without a body. The gate at the inner server block
#   of nginx.conf turns every other one, and a redirect, into an error that
#   says why, so that a browser finds no page of a server at the address of
#   the dashboard, and an agent no address past the kit.
# - The kit relays a POST only when its body is one JSON-RPC message (an
#   object with "jsonrpc": "2.0"); a batch or any other body is refused.
# - A tools/call of a tool outside the server's allow-list, of a tool whose
#   description or input schema changed since the kit first read it, of a
#   tool that the kit has not read, and of any tool of a server whose last
#   list the kit could not read (unless the server allows tools that are
#   not pinned) is answered by the kit with a JSON-RPC error that says why,
#   and does not reach the server.
# - The kit reads each tools/list response to pin the description and the
#   input schema of each tool: an SSE response with the event filter (also
#   on a GET stream, where a 2025-11-25 server may send the response of a
#   list again), a JSON response, with a Content-Length or in chunks, with
#   the body reader, up to LIST_MAX. Neither holds the response back. A
#   compressed response, a larger one, one that is not one JSON text or
#   does not end, and one that holds neither a list of tools nor an error
#   is not read; the server is then marked, and its calls are stopped until
#   a list is read.
# - A list counts as read only when it comes on the stream of the
#   tools/list that it answers, while that list is pending (the kit relayed
#   it and has not seen another answer to it). The agent takes the first
#   response with an id, on whatever stream it comes, and drops the others;
#   the kit cannot tell the order of two streams, nor see an event larger
#   than it reads until the next event of that stream. So a list that comes
#   on any other stream (a GET stream, or the stream of another request)
#   records the changes of the tools pinned before but pins nothing and
#   clears no mark; when it carries the id of a pending list, the server is
#   marked as one whose list the kit could not read, and that id no longer
#   counts on its own stream either. A server cannot clear the mark by
#   sending the old list again. A list that a 2025-11-25 server sends again
#   on a GET stream after the stream of the request ended (Last-Event-ID)
#   is read in the same way, and the agent lists the tools again to let
#   the calls run.
# - While the response of a list streams in and the kit has not read it,
#   the calls of that server are stopped: an event larger than the filter
#   reads reaches the agent without running Ruby, and the stream may stay
#   open after it; a JSON response in chunks may have reached the agent
#   whole before the chunk that ends it, at which the kit reads it.
# - When the zone of the pins is full, the server whose list could not be
#   recorded is marked in the same way, so that no change goes unnoticed.
# - A server that answers 401 with an OAuth challenge (resource_metadata)
#   is marked: the kit relays nothing more to it, because an OAuth token is
#   bound to the server and must not pass through another party.
# - Per server, tool and day it counts the calls, their time and their
#   errors. It never keeps the arguments or the results of a call.
module Kit
  module MCP
    # Records of the calls (counts per day), and the recent stopped calls.
    DICT = 'agent_kit_mcp'
    # The pins and the changes waiting for the user. Never evicted.
    PINS = 'agent_kit_mcp_pins'
    # The marks of the servers (OAuth, a list that could not be read, the
    # time of the last list read) and of a full PINS zone. A zone of their
    # own, so that a full PINS zone cannot keep a mark from being written.
    # Never evicted; a few entries per registered server.
    MARKS = 'agent_kit_mcp_marks'
    DIR = '/etc/nginx/kit-mcp'
    NAME = /\A[A-Za-z0-9_-]{1,64}\z/
    URL = %r{\A(https?)://([^/?#\s@]+)(/[^#\s]*)?\z}
    # The headers of a response that stay when the kit answers in its place.
    KEPT_HEADERS = { 'Retry-After' => :upstream_http_retry_after, 'WWW-Authenticate' => :upstream_http_www_authenticate,
                     'Mcp-Session-Id' => :upstream_http_mcp_session_id }.freeze
    # A pin keeps the text of the description and the schema up to this
    # size, so that the user can see what changed; a longer one keeps its
    # hash only.
    TEXT_MAX = 16_384
    # The longest tool name that the kit pins and names in a command: the
    # 128 characters of the MCP specification. A longer name is not pinned,
    # so its calls are stopped.
    TOOL_MAX = 128
    # The code of the error that the kit gives a stopped call: the one that
    # the MCP specification gives a call of an unknown tool.
    STOP_CODE = -32_602
    # The stopped calls that the summary lists, kept in a ring of this many
    # entries (st:0 ... st:19).
    RECENT_STOPS = 20
    # The tools of a day that the summary lists (the index ti:<day>).
    DAY_TOOLS_MAX = 2000
    STOP_KINDS = %w[not_allowed changed not_pinned].freeze
    # How much of a change's hash agent-kit-mcp diff prints, and accept
    # must give back.
    HASH_SHOWN = 16
    # How long a tools/list stays pending (pend:<server>:<id>:<request>) and in
    # flight (fly:<server>:<id>:<request>) at most: the proxy_read_timeout
    # of the relay, and a minute more. Both last only while the request of
    # the list is open: its log handler removes them, and the time bounds
    # them when a worker ends while a list is open.
    PENDING_TTL = 3660
    # A JSON-RPC id longer than this is kept as a hash in the keys above.
    ID_KEY_MAX = 128
    # The largest response of a list that the kit reads, as nginx.conf gives
    # it to the body reader and, for one event, to the event filter
    # (max_size=8m).
    LIST_MAX = '8 MB'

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
        # What the dashboard shows: the scheme and the host only. Some
        # servers put a key in the path (/s/<key>/mcp) or in the query.
        'where' => scheme + '://' + hostport,
        'allow' => entry['allow'],
        'allow_unpinned' => entry['allow_unpinned'] == true
      }
    end

    # mruby_init_worker: puts the pins, the changes and the marks that
    # pins.json kept (bin/agent-kit-mcp save-pins) back into their zones,
    # when the zones do not have them already (after a reload they have
    # them).
    def restore
      [['pins', PINS], ['changes', PINS], ['marks', MARKS]].each do |group, zone|
        dict = Nginx::SharedDict[zone]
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
      if from_a_page?(r.headers_in)
        return answer(r, 403, error_body(nil, -32_600, 'this is the address of an MCP server behind ngx-mruby-agent-kit, ' \
                                                       'for agents; a browser gets nothing here'))
      end
      name = r.uri[5..-1].to_s
      server = @servers[name]
      return answer(r, 404, error_body(nil, -32_601, "no MCP server is registered in the kit as #{name[0, 64]}")) unless server

      v.kit_mcp_server = name
      v.kit_mcp_kind = r.method == 'DELETE' ? 'delete' : 'get'
      r.store[:mcp] = name
      mark = Nginx::SharedDict[MARKS].get("oauth:#{name}")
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
        return answer(r, 400, error_body(nil, msg == 'not_message' ? -32_600 : -32_700, msg == 'not_message' ?
          'ngx-mruby-agent-kit relays a body only when it is one JSON-RPC message, an object with "jsonrpc": "2.0"; ' \
          'it does not relay a batch: send each message in a request of its own' :
          'ngx-mruby-agent-kit could not read the body as one JSON-RPC message, and did not relay it'))
      end

      method, id, tool = msg
      v.kit_mcp_method = method.to_s[0, 64] if method.is_a?(String)
      # A message without an id waits for no response: a notification, or
      # the agent's own response to a request of the server.
      v.kit_mcp_kind = id.nil? || !method.is_a?(String) ? 'notice' : 'request'
      r.store[:method] = method
      r.store[:id] = id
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
        # reader; the reader keeps each response that it reads in memory, so
        # the other responses pass without one.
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
      return answer(r, 404, error_body(nil, -32_601, 'no such server')) unless @servers.key?(name)

      v.kit_mcp_server = name
      v.kit_mcp_method = 'tools/list'
      v.kit_mcp_kind = 'request'
      r.store[:mcp] = name
      r.store[:method] = 'tools/list'
      r.store[:list] = true
      # The id that the response must carry to count as the answer to this
      # list (the store of the request is new after the internal redirect,
      # so the body is read again).
      id = begin
        r.body_json('id')
      rescue StandardError
        nil
      end
      idk = id_key(id)
      r.store[:list_id] = idk
      # The key names the request as well: clients number their requests from
      # the same value in each session, so that two lists of one id can be
      # open at once, and each answer belongs to its own request.
      r.store[:pend] = "pend:#{name}:#{idk}:#{v.request_id}"
      begin
        Nginx::SharedDict[MARKS].set(r.store[:pend], Time.now.to_i, PENDING_TTL)
      rescue Nginx::SharedDict::FullError => e
        Nginx.errlogger Nginx::LOG_ERR, "agent kit: the MCP marks dictionary is full: #{e.message}"
      end
      Nginx.return Nginx::DECLINED
    end

    # A JSON-RPC id as part of a key: its JSON text, or a hash of a long one.
    def id_key(id)
      text = canonical(id)
      text.length <= ID_KEY_MAX ? text : 'h' + Digest::SHA256.hexdigest(text)[0, 32]
    end

    # The pending lists with this id key, one for each request that is open.
    def pending(name, idk)
      Nginx::SharedDict[MARKS].keys("pend:#{name}:#{idk}:", 256)
    end

    # Removes the pending lists with this id key.
    def drop_pending(name, idk)
      return unless name && idk

      pending(name, idk).each { |k| Nginx::SharedDict[MARKS].delete(k) }
    end

    # Removes the pending list of this request and its mark in flight, and
    # no other request's: the keys name the request.
    def drop_own_list(r)
      Nginx::SharedDict[MARKS].delete(r.store[:pend]) if r.store[:pend]
      Nginx::SharedDict[MARKS].delete(r.store[:fly]) if r.store[:fly]
    end

    # The stream of this request carries the answer to the pending list
    # idk only when it is the stream of that list.
    def own_list?(r, idk)
      r.store[:list] && idk == r.store[:list_id]
    end

    # A response with the id of a pending list came on another stream than
    # the list's. The agent takes whichever response with that id comes
    # first, and the kit cannot tell which: the list's own stream may have
    # sent an event larger than the kit reads before it. The server is
    # marked, and the id no longer counts on the list's own stream. The
    # mark in flight stays with the list's request.
    def answered_elsewhere(name, idk)
      mark(name, 'unread', { 'at' => Time.now.to_i,
                             'why' => 'the response to a tools/list came on another stream than the request, so ' \
                                      'the kit cannot tell which response the agent took' })
      drop_pending(name, idk)
    end

    # Removes every pending list of a server: after an event or a body that
    # the kit could not read, which may have answered any of them, no later
    # list with their ids counts as read.
    def drop_all_pending(name)
      return unless name

      marks = Nginx::SharedDict[MARKS]
      loop do
        keys = marks.keys("pend:#{name}:", 256)
        break if keys.empty?

        keys.each { |k| marks.delete(k) }
      end
    end

    # True for a request that a page or an address bar makes a browser send:
    # a navigation, a script, an image, a worker. The fetch of a script has
    # Sec-Fetch-Dest: empty, and that of Node.js, which agents use, sends
    # Sec-Fetch-Mode: cors alone.
    def from_a_page?(h)
      dest = Kit.header(h, 'Sec-Fetch-Dest').strip.downcase
      Kit.header(h, 'Sec-Fetch-Mode').strip.downcase == 'navigate' || !(dest.empty? || dest == 'empty') ||
        !Kit.header(h, 'Service-Worker').empty?
    end

    # The access handler of the inner server block, which faces the servers:
    # the URL that servers.json registers for the name.
    def forward(r)
      server = @servers[r.uri.split('/').last.to_s]
      return Nginx.return(Nginx::HTTP_BAD_GATEWAY) unless server

      v = Nginx::Var.new
      v.kit_mcp_url = server['url']
      v.kit_mcp_host = server['host']
      v.kit_mcp_sni = server['sni']
      Nginx.return Nginx::DECLINED
    end

    # The header filter of the inner server block: lets a response go on, or
    # names in X-Accel-Redirect the location of the outer block that answers
    # in its place; nginx then drops the response's body. What an agent waits
    # for (X-Kit-Mcp-Kind, which admit set) decides what counts as an answer:
    #
    # - a request: JSON or an event stream;
    # - a GET: an event stream; anything else is what a server without one
    #   answers, 405;
    # - a message without an id, and a DELETE: the status alone;
    # - an error (400 and up): JSON, an event stream or plain text. The
    #   status of any other error stays, with a reason in plain text, since
    #   a client takes a JSON-RPC error in it for the server's own words
    #   about the revision that it speaks (2026-07-28, "Backward
    #   Compatibility").
    def gate(r)
      v = Nginx::Var.new
      h = r.headers_out
      status = v.status.to_i
      type = r.content_type.to_s.split(';')[0].to_s.strip.downcase
      kind = v.http_x_kit_mcp_kind.to_s
      challenge = Kit.header(h, 'WWW-Authenticate')
      if status == 401 && challenge.downcase.include?('resource_metadata')
        mark(r.uri.split('/').last.to_s, 'oauth', { 'at' => Time.now.to_i })
        # The agent would start an OAuth sign-in through the kit; the
        # challenge is not passed on, so that no OAuth token is sent here.
        h.delete('WWW-Authenticate')
      end
      h['X-Accel-Buffering'] = 'no'
      return refuse(h, status == 504 ? 504 : 502, 'did not answer') unless v.upstream_header_time.to_s =~ /[0-9]\z/

      if status >= 300 && status < 400
        return refuse(h, 502, "redirects to #{redirect_target(v.upstream_http_location.to_s)}. Register the URL that it " \
                              'answers at (agent-kit-mcp remove, then add, or connect again)')
      end
      sse = type == 'text/event-stream'
      return if sse || (type == 'application/json' && (kind != 'get' || status >= 400))
      return if status == 204 && kind != 'get'
      return if status >= 400 && (type == 'text/plain' || (type.empty? && v.sent_http_content_length.to_s == '0'))

      named = type.empty? ? 'without a Content-Type' : "with #{type.gsub(%r{[^a-z0-9.+/_-]}, '?')[0, 80]}"
      if status >= 400
        refuse(h, status, "answered #{status} #{named}")
      elsif kind == 'get'
        refuse(h, 405, "answered a GET #{named} instead of an event stream")
      elsif kind == 'delete'
        h['X-Accel-Redirect'] = '@kit_mcp_deleted'
      elsif kind == 'notice' || status == 202
        h['X-Accel-Redirect'] = '@kit_mcp_accepted'
      else
        refuse(h, 502, "answered #{status} #{named} instead of JSON or an event stream")
      end
    rescue StandardError => e
      Nginx.errlogger Nginx::LOG_ERR, "agent kit: the MCP gate raised #{e.class}"
      refuse(r.headers_out, 502, 'sent a response that the kit could not judge')
    end

    def refuse(h, status, why)
      h['X-Accel-Redirect'] = '@kit_mcp_refused'
      h['X-Kit-Status'] = status.to_s
      h['X-Kit-Why'] = why
    end

    # Where a redirect leads, by scheme and host: the path or the query may
    # hold a key.
    def redirect_target(location)
      m = location =~ %r{\Ahttps?://[A-Za-z0-9.:\[\]-]{1,255}(/|\?|#|\z)} ? URL.match(location.split('#')[0]) : nil
      return "#{m[1]}://#{m[2]}" if m

      location.start_with?('/') && !location.start_with?('//') ? 'another path of the same server' : 'another address'
    end

    # The content handler of @kit_mcp_refused: what the agent gets for a
    # response that the gate did not let through.
    def refused(r)
      v = Nginx::Var.new
      status = v.upstream_http_x_kit_status.to_i
      status = 502 if status < 400 || status > 599
      why = "ngx-mruby-agent-kit did not pass on a response of the MCP server #{r.store[:mcp]}: the server " \
            "#{v.upstream_http_x_kit_why}."
      out = r.headers_out
      KEPT_HEADERS.each do |header, var|
        value = v.send(var).to_s
        out[header] = value unless value.empty?
      end
      # The kit's own statuses carry a JSON-RPC error for the request.
      return answer(r, status, error_body(r.store[:id], -32_603, why)) if status == 502 || status == 504

      out['Allow'] = 'POST, DELETE' if status == 405
      r.content_type = 'text/plain'
      Nginx.rputs why + "\n"
      Nginx.return status
    end

    # [method, id, params.name] of the body, or 'invalid' (not JSON, or a
    # member given twice on the path that the kit reads) or 'not_message'
    # (a batch, or anything that is not one JSON-RPC message).
    def read_message(r)
      # body_json gives nil for a member of a body that is not an object,
      # so an array (a batch, whatever its first element) or a scalar has
      # no "jsonrpc" of "2.0".
      return 'not_message' unless r.body_json('jsonrpc') == '2.0'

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

    # A tool's name as one word of a shell command, quoted when it needs
    # it; nil for a name longer than the specification allows.
    def shell_word(tool)
      return nil if tool.length > TOOL_MAX || tool.empty?
      return tool if tool =~ %r{\A[A-Za-z0-9._/:@+=,-]+\z}

      "'" + tool.split("'", -1).join("'\\''") + "'"
    end

    # A tool's name as the text of a reason or of the dashboard: the name
    # itself, cut to the specification's length.
    def shown(tool)
      tool.length > TOOL_MAX ? tool[0, TOOL_MAX] + '...' : tool
    end

    # [kind, reason] when the kit stops the call, or nil.
    def check_call(name, server, tool)
      text = shown(tool)
      word = shell_word(tool)
      allow = server['allow']
      if allow && !allow.include?(tool)
        how = word ? "agent-kit-mcp set #{name} --allow-more #{word}" : "agent-kit-mcp set #{name} --allow-more"
        return ['not_allowed', "the tool #{text} is not in the kit's allow-list for the MCP server #{name}. If it is " \
                               "needed, the user can add it with #{how}, then agent-kit-start."]
      end

      change = parse(Nginx::SharedDict[PINS].get("chg:#{name}:#{tool}"))
      if change
        how = word ? "agent-kit-mcp diff #{name} #{word}" : "agent-kit-mcp diff #{name}"
        return ['changed', "the description or the input schema of #{text} on #{name} changed since the kit first " \
                           "read it (#{time_text(change['at'])}). It runs again after the user reviews the change with " \
                           "#{how} and accepts it with the command that diff prints."]
      end
      return nil if server['allow_unpinned']

      later = "Reconnect the server in the agent so that it lists its tools again; or the user may let tools that are " \
              "not pinned run with agent-kit-mcp set #{name} --allow-unpinned, then agent-kit-start."
      unless Nginx::SharedDict[MARKS].keys("fly:#{name}:", 1).empty?
        return ['not_pinned', "a tools/list response of #{name} is still streaming and the kit has not read it yet, so " \
                              "it cannot tell whether the description of #{text} is still the one it pinned. Call " \
                              "again when the list has arrived. #{later}"]
      end
      unread = parse(Nginx::SharedDict[MARKS].get("unread:#{name}"))
      if unread
        return ['not_pinned', "the kit could not read the last tools/list of #{name} (#{unread['why']}), so it cannot " \
                              "tell whether the description of #{text} is still the one it pinned. #{later}"]
      end
      return nil if Nginx::SharedDict[PINS].get("pin:#{name}:#{tool}")

      ['not_pinned', "the kit has not read a tools/list of #{name} that names #{text}, so it has no pinned " \
                     "description of #{text}. #{later}"]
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

    # The stopped calls go into a ring of RECENT_STOPS entries, so that the
    # newest are always the ones listed.
    def remember_stop(name, tool, kind, reason)
      dict = Nginx::SharedDict[DICT]
      now = Time.now.to_i
      seq = dict.incr('x:stop_seq', 1, Kit::SESSION_TTL)
      entry = { 'seq' => seq, 'at' => now, 'server' => name, 'tool' => shown(tool), 'kind' => kind, 'reason' => reason }
      dict.set("st:#{seq % RECENT_STOPS}", JSON.generate(entry), Kit::SESSION_TTL)
    rescue Nginx::SharedDict::FullError => e
      Nginx.errlogger Nginx::LOG_ERR, "agent kit: the MCP dictionary is full: #{e.message}"
    end

    # The header filter of both locations: marks a server whose list of tools
    # the kit cannot read.
    def header_filter(r)
      name = r.store[:mcp]
      return unless name

      v = Nginx::Var.new
      h = r.headers_out
      return unless v.status.to_i == 200

      type = r.content_type.to_s.downcase
      encoding = Kit.header(h, 'Content-Encoding').strip.downcase
      compressed = !encoding.empty? && encoding != 'identity'
      sse = type.start_with?('text/event-stream')
      if r.store[:list]
        if compressed
          unread(r, 'a compressed response')
          # The agent gets this response: no later list with its id counts.
          drop_own_list(r)
        else
          r.store[sse ? :sse : :json] = true
          r.store[:fly] = "fly:#{name}:#{r.store[:list_id]}:#{v.request_id}"
          Nginx::SharedDict[MARKS].set(r.store[:fly], Time.now.to_i, PENDING_TTL)
        end
      elsif r.method == 'GET' && sse && compressed
        # A GET stream may carry the response of a list again.
        unread(r, 'a compressed stream, which may carry a list')
        drop_all_pending(name)
      end
    rescue StandardError => e
      Nginx.errlogger Nginx::LOG_ERR, "agent kit: the MCP header filter raised #{e.class}"
    end

    def mark(name, what, value)
      Nginx::SharedDict[MARKS].set("#{what}:#{name}", JSON.generate(value))
    rescue Nginx::SharedDict::FullError => e
      Nginx.errlogger Nginx::LOG_ERR, "agent kit: the MCP marks dictionary is full: #{e.message}"
    end

    # The body reader of the tools/list location: reads a JSON response, with
    # a Content-Length or in chunks, once it has ended. It does not change
    # the response. Nginx::Filter::Body#json refuses a body that is not one
    # JSON text and a name on its path that is given twice, as the event
    # filter does for the data of an event.
    def read_list_body(r)
      return if r.store[:unread] || !r.content_type.to_s.downcase.start_with?('application/json')
      return unless Nginx::Var.new.status.to_i == 200

      body = Nginx::Filter::Body.new
      if body.truncated?
        unread(r, "a JSON response larger than the #{LIST_MAX} that the kit reads")
        return drop_own_list(r)
      end

      tools = body.json('result', 'tools')
      if tools.is_a?(Array)
        read_list(r, tools, body.json('id'))
      elsif !body.json('error').nil?
        list_error(r, body.json('id'))
      else
        unread(r, 'a JSON response with neither a list of tools nor an error')
        drop_own_list(r)
      end
    rescue StandardError => e
      unread(r, "a JSON response that the kit could not read (#{e.class})")
      drop_own_list(r)
    end

    # A list that ended in an error: the agent got no tools from it, when
    # this is the stream of the list.
    def list_error(r, id)
      idk = id_key(id)
      return if pending(r.store[:mcp], idk).empty?
      return answered_elsewhere(r.store[:mcp], idk) unless own_list?(r, idk)

      drop_own_list(r)
      r.store[:list_answered] = true
    end

    # The event filter of both locations: reads the response of a list in
    # an SSE stream (events without a name, "message"), on the stream of
    # the tools/list request or on a GET stream, where a 2025-11-25 server
    # may send it again when the agent resumes (Last-Event-ID). The events
    # of the other POST streams are not read.
    def read_list_event(r)
      return unless r.store[:list] || r.method == 'GET'

      oversize_seen(r)
      e = Nginx::Filter::Event.new
      # An event with empty data (the priming event of a 2025-11-25 server)
      # is not dispatched to the client (HTML Standard, "dispatch the
      # event"), so it answers nothing.
      return if e.data.to_s.empty?

      tools = e.json('result', 'tools')
      if tools.is_a?(Array)
        read_list(r, tools, e.json('id'))
      elsif !e.json('error').nil?
        list_error(r, e.json('id'))
      end
    rescue StandardError => e
      unread(r, "an event that the kit could not read (#{e.class})")
      drop_all_pending(r.store[:mcp])
    end

    # An event larger than the filter reads passed to the agent without
    # running Ruby; the next event of the stream finds its name in
    # $mruby_event_oversize. It may have answered any pending list.
    def oversize_seen(r)
      return if r.store[:oversize] || Nginx::Var.new.mruby_event_oversize.to_s.empty?

      r.store[:oversize] = true
      unread(r, 'an event of its stream was larger than the 8 MB that the kit reads')
      drop_all_pending(r.store[:mcp])
    end

    def unread(r, why)
      return unless r.store[:mcp]

      r.store[:unread] = true
      mark(r.store[:mcp], 'unread', { 'at' => Time.now.to_i, 'why' => why })
    end

    # Pins the description and the input schema of each tool the first time
    # the kit reads them, and records a change of them, which stops the
    # calls of that tool until the user accepts it. When the zone of the
    # pins is full, the server is marked as one whose list was not read,
    # which stops its calls: a change that could not be recorded must not
    # let the tool run.
    # Only a list that comes on the stream of a pending tools/list with its
    # id answers that list: it pins new tools and clears the marks. Any
    # other list only records changes of the tools pinned before, and one
    # with the id of a pending list marks the server (answered_elsewhere).
    def read_list(r, tools, id)
      name = r.store[:mcp]
      return unless name

      idk = id_key(id)
      marks = Nginx::SharedDict[MARKS]
      pending = !pending(name, idk).empty?
      answer = own_list?(r, idk) && !marks.get(r.store[:pend]).nil?
      dict = Nginx::SharedDict[PINS]
      now = Time.now.to_i
      tools.each do |t|
        next unless t.is_a?(Hash) && t['name'].is_a?(String) && !t['name'].empty? && t['name'].length <= TOOL_MAX

        text = canonical({ 'description' => t['description'], 'inputSchema' => t['inputSchema'] })
        seen = { 'h' => Digest::SHA256.hexdigest(text), 'at' => now }
        seen['text'] = text if text.bytesize <= TEXT_MAX
        key = "#{name}:#{t['name']}"
        pin = parse(dict.get("pin:#{key}"))
        if pin.nil?
          dict.set("pin:#{key}", JSON.generate(seen)) if answer
        elsif pin['h'] != seen['h']
          change = parse(dict.get("chg:#{key}"))
          dict.set("chg:#{key}", JSON.generate(seen)) unless change && change['h'] == seen['h']
        end
      end
      unless answer
        answered_elsewhere(name, idk) if pending
        return
      end

      marks.set("listed:#{name}", now)
      marks.delete("unread:#{name}")
      marks.delete('full')
      drop_own_list(r)
      r.store[:list_read] = true
    rescue Nginx::SharedDict::FullError => e
      Nginx.errlogger Nginx::LOG_ERR, "agent kit: the MCP pins dictionary is full: #{e.message}"
      mark(name, 'unread', { 'at' => Time.now.to_i, 'why' => "the kit's memory for pinned descriptions is full",
                             'full' => true })
      begin
        Nginx::SharedDict[MARKS].set('full', JSON.generate({ 'at' => Time.now.to_i, 'server' => name }))
      rescue Nginx::SharedDict::FullError
        nil
      end
      if answer
        drop_own_list(r)
        r.store[:list_read] = true
      elsif pending
        drop_pending(name, idk)
      end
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

    # The log handler of both locations: marks a list that the kit did not
    # read in its stream, counts the request per server and day, and a
    # tools/call per tool and day.
    def record(r)
      st = r.store
      name = st[:mcp]
      return unless name

      v = Nginx::Var.new
      status = v.status.to_i
      if st[:list] || r.method == 'GET'
        # An event larger than 8 MB that no later event of the stream
        # followed.
        oversize_seen(r)
      end
      if st[:list]
        # A response that ended without the kit reading the list in it. A
        # stream: the server may still send the list on a GET stream
        # (2025-11-25), which the kit reads but does not count. A JSON
        # response: it broke off, so the body reader did not run, or it
        # answered another id. The server stays marked until the agent
        # lists the tools again. The list is no longer pending in any case,
        # so that no later list with its id counts, however long after the
        # agent stopped waiting for it.
        if status == 200 && (st[:sse] || st[:json]) && !st[:list_read] && !st[:list_answered] && !st[:unread]
          unread(r, st[:sse] ? 'its stream ended before the kit read a list in it: the server may send the ' \
                               'response on another stream' :
                               'its JSON response ended before the kit read the list that it asked for')
        end
        drop_own_list(r)
      end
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
      index_tool(dict, day, name, tool, ttl) if dict.incr("#{tkey}n", 1, ttl) == 1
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

    # The tools called on a day, in one entry, so that the summary lists
    # them without scanning the keys of the zone. One worker writes it.
    def index_tool(dict, day, name, tool, ttl)
      key = "ti:#{day}"
      list = parse(dict.get(key)) || []
      return if list.length >= DAY_TOOLS_MAX || list.include?([name, tool])

      list << [name, tool]
      dict.set(key, JSON.generate(list), ttl)
    end

    # The part of /api/summary about the MCP servers.
    def summary
      pins = Nginx::SharedDict[PINS]
      marks = Nginx::SharedDict[MARKS]
      dict = Nginx::SharedDict[DICT]
      day = Kit.today
      rows = @servers.keys.sort.map do |name|
        s = @servers[name]
        changed = pins.keys("chg:#{name}:", 4096).map do |k|
          c = parse(pins.get(k)) || {}
          { 'tool' => shown(k[(name.length + 5)..-1]), 'at' => c['at'] }
        end
        today = {}
        %w[requests lists calls errors stopped].each { |f| today[f] = dict.get("d:#{day}:#{name}:#{f}").to_i }
        {
          'name' => name, 'where' => s['where'], 'allow' => s['allow'], 'allow_unpinned' => s['allow_unpinned'],
          'pinned' => pins.keys("pin:#{name}:", 4096).length,
          'changed' => changed.sort { |a, b| a['tool'] <=> b['tool'] },
          'listed_at' => marks.get("listed:#{name}"),
          'oauth' => parse(marks.get("oauth:#{name}")), 'unread' => parse(marks.get("unread:#{name}")),
          'today' => today, 'last' => dict.get("last:#{name}")
        }
      end
      tools = []
      index = parse(dict.get("ti:#{day}")) || []
      index.each do |name, tool|
        base = "t:#{day}:#{name}:#{tool}:"
        next unless dict.get("#{base}n")

        row = { 'server' => name, 'tool' => tool }
        (%w[n ms max errors stopped last] + STOP_KINDS).each { |f| row[f] = dict.get("#{base}#{f}").to_i }
        tools << row
      end
      stops = (0...RECENT_STOPS).map { |i| parse(dict.get("st:#{i}")) }.compact
      {
        'date' => day,
        'servers' => rows,
        'tools' => tools.sort { |a, b| [a['server'], b['n'] * -1, a['tool']] <=> [b['server'], a['n'] * -1, b['tool']] },
        'stopped_calls' => stops.sort { |a, b| b['seq'].to_i <=> a['seq'].to_i },
        'pins_full' => parse(marks.get('full')),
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
      marks = Nginx::SharedDict[MARKS]
      out = { 'pins' => {}, 'changes' => {}, 'marks' => {} }
      @servers.each_key do |name|
        pins.keys("pin:#{name}:", 4096).each { |k| out['pins'][k] = pins.get(k) }
        pins.keys("chg:#{name}:", 4096).each { |k| out['changes'][k] = pins.get(k) }
        %w[oauth unread].each { |m| out['marks']["#{m}:#{name}"] = marks.get("#{m}:#{name}") if marks.get("#{m}:#{name}") }
      end
      answer(r, 200, out)
    end

    # POST /api/mcp/accept with the control token and {"server": ...,
    # "tool": ..., "hash": ...}: the changed description becomes the pin,
    # and the calls of the tool go on, only when the change still has the
    # hash that agent-kit-mcp diff showed the user (its first HASH_SHOWN
    # hexadecimal digits), so that a description that changed again after
    # the user read it is not accepted unseen.
    # POST /api/mcp/forget with {"server": ...}: removes the pins, the
    # changes and the marks of the server, which the next list pins again.
    def control(r)
      v = Nginx::Var.new
      v.kit_api = 'control'
      return answer(r, 405, { 'error' => 'use POST' }) unless r.method == 'POST'
      return unless Kit.control_allowed?(r)

      name, tool, hash = begin
        [r.body_json('server'), r.body_json('tool'), r.body_json('hash')]
      rescue Nginx::JSONError, ArgumentError, RuntimeError
        return answer(r, 400, { 'error' => 'the body is a JSON object with "server" and, for accept, "tool" and "hash"' })
      end
      return answer(r, 404, { 'error' => 'no MCP server is registered under that name' }) unless @servers.key?(name)

      pins = Nginx::SharedDict[PINS]
      if r.uri.end_with?('/accept')
        unless tool.is_a?(String) && hash.is_a?(String) && hash.length == HASH_SHOWN && hash =~ /\A[0-9a-f]+\z/
          return answer(r, 400, { 'error' => 'accept needs the tool and the hash that agent-kit-mcp diff printed for its change' })
        end

        key = "#{name}:#{tool}"
        c = pins.get("chg:#{key}")
        return answer(r, 200, { 'accepted' => [] }) unless c

        unless (parse(c) || {})['h'].to_s.start_with?(hash)
          return answer(r, 409, { 'error' => 'the description changed again since agent-kit-mcp diff showed it; run diff ' \
                                             'again and review the change that it shows now' })
        end
        begin
          pins.set("pin:#{key}", c)
        rescue Nginx::SharedDict::FullError
          return answer(r, 507, { 'error' => "the kit's memory for pinned descriptions is full; run agent-kit-mcp " \
                                             'forget for a server that you no longer use, then accept again' })
        end
        pins.delete("chg:#{key}")
        return answer(r, 200, { 'accepted' => [tool] })
      end
      done = []
      %w[pin chg].each { |p| pins.keys("#{p}:#{name}:", 4096).each { |k| done << k if pins.delete(k) } }
      marks = Nginx::SharedDict[MARKS]
      %w[oauth unread listed].each { |m| done << m if marks.delete("#{m}:#{name}") }
      %w[pend fly].each { |p| marks.keys("#{p}:#{name}:", 4096).each { |k| marks.delete(k) } }
      marks.delete('full')
      answer(r, 200, { 'forgotten' => done.length })
    end

    # Removes the records of the calls (POST /api/reset); the pins stay.
    def reset
      removed = 0
      dict = Nginx::SharedDict[DICT]
      %w[d: t: ti: st: last: x:].each do |prefix|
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
