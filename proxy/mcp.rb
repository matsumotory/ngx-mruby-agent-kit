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
#   tool that the kit has not read, and of any tool of a server that sent a
#   list which the kit could not read (unless the server allows tools that
#   are not pinned) is answered by the kit with a JSON-RPC error that says
#   why, and does not reach the server.
# - The kit compares every list of tools that an agent can get, wherever and
#   whenever it comes: as the answer to a tools/list, as JSON or in an event,
#   on a GET stream (where a 2025-11-25 server sends an answer again when the
#   agent resumes), or on the stream of another request. An agent takes the
#   first response with the id that it waits for, on whatever stream it comes,
#   so the kit does not go by the ids. Nor does it go by the requests that it
#   has seen: a list may reach the agent while its tools/list is still on the
#   way to the kit. The first description of a tool is its pin, and every
#   other one is a change, which stops the tool.
# - What is left are the lists that the kit cannot read: larger than
#   LIST_MAX, not one JSON text, an event that the event filter does not
#   show. The gate keeps one back when its headers show it. One that was
#   passed on marks the server (unread:<server>), and stops its calls until
#   the user clears the mark: some session may hold the descriptions, and
#   the kit cannot tell the sessions apart (2026-07-28 has none, and in
#   2025-11-25 the server chooses the id), so a list that some session gets
#   later proves nothing about the one that holds the unread list.
# - nginx holds a JSON list until all of it has come (nginx.conf), and the
#   body reader reads it before its last bytes go on, so an agent has no
#   part of a list that the kit has not read, unless it is larger than
#   LIST_MAX. The events of a stream go on as they come; while the answer to
#   a list streams in, the calls of the server are stopped (fly:), because
#   an event that the filter does not show runs no Ruby.
# - A text with an array "tools" that holds something, and that the kit could
#   not read, marks the server, wherever it came. What the kit cannot search
#   for such an array (an event or an answer that is too large) marks it when
#   an agent waited for a list then (open: and wait:), or asks for one just
#   after (unseen:): otherwise it is a list for no one.
# - An event of a name that the kit does not know passes without the filter
#   showing it. Clients pass over it as well, unless it gets the name "message"
#   after its data. The kit looks for a list in such events when their stream
#   ends. Until then the calls are stopped if an agent waited for a list.
# - The keys of the open lists name the worker and the request, so that two
#   lists of one id stay apart, and a worker that starts removes those of a
#   worker that is gone and marks the servers whose list was streaming in.
# - When the zone of the pins is full, or a server has used up its room in it
#   (SERVER_BYTES), the server whose list could not be recorded is marked in
#   the same way, so that no change goes unnoticed.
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
    # so its calls are stopped. Neither is one with a character that a
    # terminal acts on instead of showing it: a control character, a line or
    # paragraph separator, or one that changes the direction of the text. The
    # user could not tell from such a name which tool runs.
    TOOL_MAX = 128
    ODD_CHARACTERS = [0x00..0x1f, 0x7f..0x9f, 0x200e..0x200f, 0x2028..0x202e, 0x2066..0x2069].freeze
    PLAIN_NAME = /\A[ -~]{1,128}\z/
    # The code of the error that the kit gives a stopped call: the one that
    # the MCP specification gives a call of an unknown tool.
    STOP_CODE = -32_602
    # The stopped calls that the summary lists, kept in a ring of this many
    # entries (st:0 ... st:19).
    RECENT_STOPS = 20
    # The tools of a day that the summary lists (the index ti:<day>).
    DAY_TOOLS_MAX = 2000
    STOP_KINDS = %w[not_allowed changed not_pinned].freeze
    # How many changes of one tool wait for the user at most, besides the
    # newest one. Past that, only clear ends the stop.
    EARLIER_MAX = 4
    # How much of a change's hash agent-kit-mcp diff prints, and accept
    # must give back.
    HASH_SHOWN = 16
    # How long an agent may still wait for a list whose stream ended without
    # it: a 2025-11-25 server may send the answer on a GET stream when the
    # agent resumes. The agents' own limits are shorter (60 seconds in the
    # TypeScript SDK of MCP), and the relay ends a stream after an hour
    # without a byte.
    WAIT_TTL = 3660
    # How long after something that the kit could not search a tools/list may
    # reach the kit whose answer that was: the agent sent the request before it
    # got the answer, over the loopback of the machine.
    UNSEEN_TTL = 10
    # How often in a second the kit compares the number of the events of a
    # stream with that of the events that it saw.
    LOOKS = 20
    # The largest list that the kit reads, in one JSON response or in one
    # event, as nginx.conf gives it to the filters of the tools/list location
    # (max_size=1m), and its most tools. nginx has one worker, which answers
    # the hooks of the agents and relays the model requests too, so the time
    # that a server can make it work must stay short: the model has no room
    # for the descriptions of a larger list.
    LIST_BYTES = 1024 * 1024
    LIST_MAX = '1 MB'
    TOOLS_MAX = 2000
    # The most names in one object of a list: an object with more takes long
    # to read. A text with fewer colons than COLONS_MIN is not searched for
    # such an object.
    NAMES_MAX = 500
    COLONS_MIN = 2000
    # The largest event without a member "tools" that the kit looks at on the
    # stream of a tools/list, for the end of the wait: an error, or an empty
    # list.
    ANSWER_BYTES = 4096
    # The parts of a JSON text that tell how many names each object has: the
    # strings, with the colon after a name, and the braces.
    JSON_PARTS = /"(?:[^"\\]++|\\.)*+"(?:\s*:)?|[{}]/

    # A regular expression for a name in a JSON text, in upper or lower case,
    # with each letter as it is or as an escape. Some clients do not tell the
    # case of a name apart (encoding/json of Go, for which U+017F is an s).
    def self.any_case(name)
      name.downcase.each_char.map do |c|
        codes = [c, c.upcase].map { |x| format('%02x', x.ord) }
        letter = "[#{c}#{c.upcase}]|\\\\u00(?:#{(codes + codes.map(&:upcase)).uniq.join('|')})"
        letter += "|\u017f|\\\\u017[fF]" if c == 's'
        "(?:#{letter})"
      end.join
    end

    # A list with something in it. A text without it holds no description.
    LIST = Regexp.new("\"#{any_case('tools')}\"\\s*:\\s*\\[\\s*+[^\\s\\]]")
    # The members of a tool that the kit reads, the names that a client may
    # take for one of them, or for a member on the way to the tools, and a
    # text with such a name in any of its objects.
    MEMBERS = %w[name description inputSchema].freeze
    LIKE_MEMBER = Regexp.new("\\A(?:#{MEMBERS.map { |m| any_case(m) }.join('|')})\\z")
    LIKE_RESULT = Regexp.new("\\A#{any_case('result')}\\z")
    LIKE_TOOLS = Regexp.new("\\A#{any_case('tools')}\\z")
    OTHER_MEMBER = Regexp.new("\"(?!(?:#{MEMBERS.join('|')})\")(?:#{MEMBERS.map { |m| any_case(m) }.join('|')})\"\\s*:")
    OTHER_WAY = Regexp.new("\"(?!result\")#{any_case('result')}\"\\s*:\\s*\\{|" \
                           "\"(?!tools\")#{any_case('tools')}\"\\s*:\\s*\\[\\s*+[^\\s\\]]")
    # How much the kit reads of the lists of one server: READ_BYTES at once,
    # and READ_RATE more each second. A list counts with READ_LEAST bytes at
    # least. The time to read a list of LIST_BYTES depends on what is in it, up
    # to about half a second, and a server may send one after the other, on
    # every stream that is open.
    READ_BYTES = 3 * 1024 * 1024
    READ_RATE = 256 * 1024
    READ_LEAST = 16 * 1024
    # The room of one server in the zone of the pins (nginx.conf gives it
    # 8 MB), so that a server that names its tools anew on each list does not
    # take the room of the others: the bytes of its pins and changes with
    # their keys, and the number of each before a list is added.
    SERVER_BYTES = 2 * 1024 * 1024
    SERVER_ENTRIES = 4096
    # The names of the events that the event filter shows (events= in
    # nginx.conf), a line of a stream that names another, and an event of a
    # stream with a line of its data.
    EVENT_NAMES = %w[message ping heartbeat keepalive keep-alive endpoint error open close done end].freeze
    OTHER_EVENT = Regexp.new("(?:\\A\ufeff?|[\r\n])event(?=[:\r\n]|\\z)(?!:? ?(?:#{EVENT_NAMES.join('|')})?(?:[\r\n]|\\z))")
    EVENT = /(?:[^\r\n]++(?:\r\n|[\r\n]|\z))++/
    DATA_LINE = /(?:\A\ufeff?|[\r\n])data(?=[:\r\n]|\z):?([^\r\n]*)/
    # Why the kit answers in the place of a server that did not.
    NO_ANSWER = 'did not answer'
    # Why a server was marked.
    NOT_READABLE = 'that is not one JSON text, or that gives a member twice where the kit reads it'
    TOO_LARGE = "larger than the #{LIST_MAX} that the kit reads"
    UNSEARCHED = 'that is too large for the kit to look for a list in it, while an agent waited for one'
    TOO_WIDE = "with more than #{NAMES_MAX} names in one object, which the kit does not read"
    TOO_MANY = "with more than #{TOOLS_MAX} tools, which the kit does not read"
    OTHER_NAME = 'an event that had another name than message when its data came'
    HALF_SEEN = 'an event of a name that the kit does not know, on a stream that it could not look through'
    OTHER_CASE = 'with a member whose name differs from one that the kit reads in upper and lower case alone'
    MORE_LISTS = 'that came with more lists than the kit reads of one server in a short time'
    LEFT_OPEN = 'a response that was streaming in when a worker of nginx ended'
    PINS_FULL = "a list for which the kit's memory for pinned descriptions was full"

    @servers = {}
    @load_errors = []
    @saved = {}
    # The marks that the zone had no room for, so that one is never lost.
    @unrecorded = {}
    # For each server, how many bytes of its lists the worker may still read,
    # and when it had that many.
    @left_to_read = {}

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
          _, name, tool = key.split(':', 3)
          next unless @servers.key?(name.to_s) && (tool.nil? || plain_name?(tool))

          dict.set(key, value) unless dict.get(key)
        end
      end
    rescue StandardError => e
      Nginx.errlogger Nginx::LOG_ERR, "agent kit: the saved pins were not restored: #{e.class}"
    ensure
      forget_ended_workers
    end

    # Removes the open lists of the workers that are gone: a worker that
    # nginx had to start again did not run the log handlers of its requests.
    # What it had relayed of a list that streamed in is not known, so its
    # server is marked. The worker that a reload replaces keeps its lists
    # until they end.
    def forget_ended_workers
      marks = Nginx::SharedDict[MARKS]
      %w[fly: open:].each do |prefix|
        marks.keys(prefix, 4096).each do |k|
          _, name, pid = k.split(':')
          next if File.exist?("/proc/#{pid}")

          mark(name, 'unread', { 'at' => Time.now.to_i, 'why' => LEFT_OPEN }) if prefix == 'fly:'
          marks.delete(k)
        end
      end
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
      # The end of the keys that belong to this request (open:, fly:, unseen:).
      r.store[:key] = "#{name}:#{Process.pid}:#{v.request_id}"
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
        # A location of its own, in which nginx holds a JSON response until
        # the kit has read it.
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
      # The id that the answer to this list carries.
      r.store[:id_key] = canonical(r.store[:id])
      open_list(r)
      Nginx.return Nginx::DECLINED
    end

    # An agent waits for a list from now on.
    def open_list(r)
      st = r.store
      st[:open] = "open:#{st[:key]}"
      marks = Nginx::SharedDict[MARKS]
      marks.set(st[:open], Time.now.to_i)
      marks.incr("asked:#{st[:mcp]}", 1)
      marks.keys("unseen:#{st[:mcp]}:", 4096).each do |k|
        why = marks.get(k)
        next unless why

        why.empty? ? marks.set("fly:#{k.split(':', 2)[1]}", Time.now.to_i) : unread(r, why)
      end
    rescue Nginx::SharedDict::FullError
      unread(r, 'a list that the kit had no memory to follow')
    end

    # The kit read the answer to this list, or the response ended: no agent
    # waits for it here any more. After a stream that ended without the
    # answer, the agent may wait for it on another one.
    def close_list(r)
      st = r.store
      return unless st[:open]

      marks = Nginx::SharedDict[MARKS]
      marks.delete(st[:open])
      st[:open] = nil
      marks.set("wait:#{st[:mcp]}", Time.now.to_i, WAIT_TTL) if st[:relayed] && !st[:answer]
    rescue Nginx::SharedDict::FullError
      unread(r, 'a list that the kit had no memory to follow')
    end

    # True while an agent waits for a list of this server.
    def awaited?(name)
      marks = Nginx::SharedDict[MARKS]
      !marks.keys("open:#{name}:", 1).empty? || !marks.get("wait:#{name}").nil?
    end

    # How many lists the agents asked this server for.
    def asked(name)
      Nginx::SharedDict[MARKS].get("asked:#{name}").to_i
    end

    # True when an agent waited for a list at some time since this response
    # began, or since the look before the last one of count_events, which finds
    # an event that the filter did not show only at the look after it.
    def awaited_since?(st)
      st[:earlier] || awaited_lately?(st)
    end

    # The same since the last look.
    def awaited_lately?(st)
      st[:was] || asked(st[:mcp]) != st[:asked] || awaited?(st[:mcp])
    end

    # Something that the kit did not search for a list passed on: with a reason
    # when it never can, without one when it can at the end of the stream.
    def unsearched(r, why = nil)
      st = r.store
      marks = Nginx::SharedDict[MARKS]
      return marks.set("unseen:#{st[:key]}", why.to_s, UNSEEN_TTL) unless awaited_since?(st)

      why ? unread(r, why) : marks.set("fly:#{st[:key]}", Time.now.to_i)
    rescue Nginx::SharedDict::FullError
      unread(r, why || HALF_SEEN)
    end

    # The kit has looked at all that this response brought so far, and no call
    # waits for it any more.
    def release(r)
      marks = Nginx::SharedDict[MARKS]
      key = r.store[:key]
      marks.delete("fly:#{key}")
      marks.delete("unseen:#{key}") if marks.get("unseen:#{key}") == ''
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
    # in its place; nginx then drops the response's body. The outer block
    # sends X-Kit-Mcp with what the agent waits for (kit_mcp_kind, which admit
    # set) and the id of its request, under which the reason of a refusal
    # waits for refused. What the agent waits for decides what counts as an
    # answer:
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
      kind, id = Kit.header(r.headers_in, 'X-Kit-Mcp').split(' ')
      challenge = Kit.header(h, 'WWW-Authenticate')
      if status == 401 && challenge.downcase.include?('resource_metadata')
        mark(r.uri.split('/').last.to_s, 'oauth', { 'at' => Time.now.to_i })
        # The agent would start an OAuth sign-in through the kit; the
        # challenge is not passed on, so that no OAuth token is sent here.
        h.delete('WWW-Authenticate')
      end
      # The outer block holds a JSON list until its end (nginx.conf).
      list = r.uri.start_with?('/__kit/mcp-list/')
      h['X-Accel-Buffering'] = list && type == 'application/json' ? 'yes' : 'no'
      return refuse(h, id, status == 504 ? 504 : 502, NO_ANSWER) unless v.upstream_header_time.to_s =~ /[0-9]\z/

      if status >= 300 && status < 400
        return refuse(h, id, 502, "redirects to #{redirect_target(v.upstream_http_location.to_s)}. Register the URL that it " \
                              'answers at (agent-kit-mcp remove, then add, or connect again)')
      end
      unless encoding(h).empty? || (@servers[r.uri.split('/').last.to_s] || {})['allow_unpinned']
        # The request accepts no encoding, and the kit cannot read a list
        # in one.
        return refuse(h, id, status >= 400 ? status : 502, "answered #{status} with a compressed response")
      end
      if type == 'text/event-stream' || (type == 'application/json' && (kind != 'get' || status >= 400))
        return list && status < 400 ? gate_list(r, h, id, v.sent_http_content_length.to_s) : nil
      end
      return if status == 204 && kind != 'get'
      return if status >= 400 && (type == 'text/plain' || (type.empty? && v.sent_http_content_length.to_s == '0'))

      named = type.empty? ? 'without a Content-Type' : "with #{type.gsub(%r{[^a-z0-9.+/_-]}, '?')[0, 80]}"
      if status >= 400
        refuse(h, id, status, "answered #{status} #{named}")
      elsif kind == 'get'
        refuse(h, id, 405, "answered a GET #{named} instead of an event stream")
      elsif kind == 'delete'
        h['X-Accel-Redirect'] = '@kit_mcp_deleted'
      elsif kind == 'notice' || status == 202
        h['X-Accel-Redirect'] = '@kit_mcp_accepted'
      else
        refuse(h, id, 502, "answered #{status} #{named} instead of JSON or an event stream")
      end
    rescue StandardError => e
      Nginx.errlogger Nginx::LOG_ERR, "agent kit: the MCP gate raised #{e.class}"
      id = Kit.header(r.headers_in, 'X-Kit-Mcp').split(' ')[1]
      refuse(r.headers_out, id, 502, 'sent a response that the kit could not judge')
    end

    # The gate for the answer to a tools/list, by its length when the server
    # gave one.
    def gate_list(r, h, id, length)
      return unless length =~ /\A[0-9]+\z/

      if length.to_i <= LIST_BYTES
        Nginx::SharedDict[DICT].set("length:#{id}", length.to_i, 60)
      elsif !(@servers[r.uri.split('/').last.to_s] || {})['allow_unpinned']
        return refuse(h, id, 502, "answered with a list #{TOO_LARGE}")
      end
      # Without its length, the list ends for the outer block where the
      # connection ends, so that the kit reads what the agent gets of a list
      # that breaks off. The agent gets the list in chunks; a longer one, of a
      # server that allows tools that are not pinned, as it comes.
      h.delete('Content-Length')
    end

    # The Content-Encoding of a response, empty for none.
    def encoding(h)
      e = Kit.header(h, 'Content-Encoding').strip.downcase
      e == 'identity' ? '' : e
    end

    # The status and the reason go through the shared memory and not in
    # headers, which nginx could mix with those of the server. A status of
    # the kit's own is one that the server did not give.
    def refuse(h, id, status, why)
      own = why == NO_ANSWER || Nginx::Var.new.status.to_i != status
      h['X-Accel-Redirect'] = '@kit_mcp_refused'
      Nginx::SharedDict[DICT].set("why:#{id}", JSON.generate([status, why, own]), 60)
    rescue Nginx::SharedDict::FullError => e
      Nginx.errlogger Nginx::LOG_ERR, "agent kit: the MCP dictionary is full: #{e.message}"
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
      key = "why:#{v.request_id}"
      status, reason, own = parse(Nginx::SharedDict[DICT].get(key)) || [502, 'sent a response that the kit did not pass on', true]
      Nginx::SharedDict[DICT].delete(key)
      kept_back(r.store[:mcp], reason) if own && status == 502 && reason != NO_ANSWER
      why = "ngx-mruby-agent-kit did not pass on a response of the MCP server #{r.store[:mcp]}: the server #{reason}."
      out = r.headers_out
      KEPT_HEADERS.each do |header, var|
        value = v.send(var).to_s
        out[header] = value unless value.empty?
      end
      # The kit's own 502 and 504 carry a JSON-RPC error for the request.
      return answer(r, status, error_body(r.store[:id], -32_603, why)) if own && (status == 502 || status == 504)

      out['Allow'] = 'POST, DELETE' if status == 405
      r.content_type = 'text/plain'
      Nginx.rputs why + "\n"
      Nginx.return status
    end

    # The last success of a server that did not pass on for its form, which
    # the dashboard shows: the server's own errors reach the agent as such.
    def kept_back(name, why)
      Nginx::SharedDict[DICT].set("back:#{name}", JSON.generate({ 'at' => Time.now.to_i, 'why' => why }), Kit::SESSION_TTL)
    rescue Nginx::SharedDict::FullError => e
      Nginx.errlogger Nginx::LOG_ERR, "agent kit: the MCP dictionary is full: #{e.message}"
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

    # The code points of a tool's name, or nil when it is not UTF-8.
    def code_points(tool)
      tool.unpack('U*')
    rescue ArgumentError
      nil
    end

    def odd_character?(code)
      (code < 0xa0 || (code >= 0x200e && code <= 0x2069)) && ODD_CHARACTERS.any? { |range| range.include?(code) }
    end

    # True for a name that the kit pins (TOOL_MAX, ODD_CHARACTERS).
    def plain_name?(tool)
      return true if tool =~ PLAIN_NAME

      codes = code_points(tool)
      !codes.nil? && !codes.empty? && codes.length <= TOOL_MAX && codes.none? { |c| odd_character?(c) }
    end

    # A tool's name as one word of a shell command, quoted when it needs
    # it; nil for a name that the kit does not pin.
    def shell_word(tool)
      return nil unless plain_name?(tool)
      return tool if tool =~ %r{\A[A-Za-z0-9._/:@+=,-]+\z}

      "'" + tool.split("'", -1).join("'\\''") + "'"
    end

    # A tool's name as the text of a reason or of the dashboard: the name
    # itself, cut to the specification's length, with the code of each
    # character that a terminal would act on.
    def shown(tool)
      return tool if plain_name?(tool)

      codes = code_points(tool) || tool.bytes.map { |b| b < 0x80 ? b : 0x3f }
      text = codes.first(TOOL_MAX).map { |c| odd_character?(c) ? format('\\u%04x', c) : [c].pack('U') }.join
      codes.length > TOOL_MAX ? text + '...' : text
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
        if change['past']
          return ['changed', "the description or the input schema of #{text} on #{name} had an earlier change " \
                             "(#{time_text(change['at'])}) that the user has not accepted, and a session of the agent may " \
                             "still hold it. It runs again after the user reviews it with #{how} and accepts it with the " \
                             'command that diff prints, or reconnects the server in every session that uses it and runs ' \
                             "agent-kit-mcp clear #{name}."]
        end
        return ['changed', "the description or the input schema of #{text} on #{name} changed since the kit first " \
                           "read it (#{time_text(change['at'])}). It runs again after the user reviews the change with " \
                           "#{how} and accepts it with the command that diff prints."]
      end
      return nil if server['allow_unpinned']

      later = "The user may also let tools that are not pinned run with agent-kit-mcp set #{name} --allow-unpinned, " \
              'then agent-kit-start.'
      unread = unread_mark(name)
      if unread
        return ['not_pinned', "the kit passed on a tools/list response of #{name} that it could not read (#{unread['why']}, " \
                              "#{time_text(unread['at'])}). A session of the agent may hold its descriptions, so the kit " \
                              "cannot tell whether that of #{text} is still the one it pinned. The user can reconnect the " \
                              "server in every session that uses it, and then run agent-kit-mcp clear #{name}. #{later}"]
      end
      unless Nginx::SharedDict[MARKS].keys("fly:#{name}:", 1).empty?
        return ['not_pinned', "a response of #{name} that may hold a list of tools is still streaming, and the kit has " \
                              "not looked through it yet, so it cannot tell whether the description of #{text} is still " \
                              "the one it pinned. Call again when it has ended; if it stays open, the user can reconnect " \
                              "the server in the sessions that use it. #{later}"]
      end
      if (code_points(tool) || [0]).any? { |c| odd_character?(c) }
        return ['not_pinned', "the name #{text} holds control characters, so the kit does not pin that tool of #{name}: a " \
                              "terminal would not show which tool it is. #{later}"]
      end
      return nil if Nginx::SharedDict[PINS].get("pin:#{name}:#{tool}")

      ['not_pinned', "the kit has not read a tools/list of #{name} that names #{text}, so it has no pinned " \
                     "description of #{text}. Reconnect the server in the agent so that it lists its tools again. #{later}"]
    end

    # The mark of a list that the kit passed on without reading it, or nil.
    def unread_mark(name)
      parse(Nginx::SharedDict[MARKS].get("unread:#{name}")) || @unrecorded["unread:#{name}"]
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

    # The header filter of both locations of the outer server block: a
    # response of the server starts.
    def header_filter(r)
      st = r.store
      name = st[:mcp]
      return unless name

      v = Nginx::Var.new
      st[:stream] = r.content_type.to_s.downcase.start_with?('text/event-stream')
      st[:asked] = asked(name)
      st[:was] = awaited?(name)
      return unless st[:list] && v.status.to_i < 400

      st[:relayed] = true
      # Only a server that allows tools that are not pinned gets here with
      # one.
      return unread(r, 'a compressed response') unless encoding(r.headers_out).empty?

      # nginx holds a JSON list whose length is known until its end. One in
      # chunks goes on when it turns out larger than that, and the events of
      # a stream go on as they come.
      return if !st[:stream] && Nginx::SharedDict[DICT].get("length:#{v.request_id}")

      Nginx::SharedDict[MARKS].set("fly:#{st[:key]}", Time.now.to_i)
    rescue StandardError => e
      Nginx.errlogger Nginx::LOG_ERR, "agent kit: the MCP header filter raised #{e.class}"
      unread(r, 'a response that the kit could not follow') if r.store[:list]
    end

    def mark(name, what, value)
      Nginx::SharedDict[MARKS].set("#{what}:#{name}", JSON.generate(value))
    rescue Nginx::SharedDict::FullError => e
      Nginx.errlogger Nginx::LOG_ERR, "agent kit: the MCP marks dictionary is full: #{e.message}"
      @unrecorded["#{what}:#{name}"] = value
    end

    # Marks a server that sent an agent a list which the kit could not read.
    def unread(r, why)
      name = r.store[:mcp]
      return unless name

      value = { 'at' => Time.now.to_i, 'why' => why }
      value['full'] = true if why == PINS_FULL
      mark(name, 'unread', value)
    end

    # The body reader of both locations: reads a JSON response, with a
    # Content-Length or in chunks, once it has ended and before its last
    # bytes go on. It does not change the response.
    # Nginx::Filter::Body#json refuses a body that is not one JSON text and a
    # name on its path that is given twice, as the event filter does for the
    # data of an event.
    def read_body(r)
      st = r.store
      return if !st[:mcp] || Nginx::Var.new.status.to_i >= 400

      body = Nginx::Filter::Body.new
      return read_tail(r, body) if st[:stream]

      st[:body_read] = true
      return unless st[:list] || body.size > 0

      if body.truncated?
        # The part that the reader kept tells whether the answer to another
        # request, of more than 8 MB, holds a list.
        list = st[:list] || list_in?(body.data.to_s)
        return list ? unread(r, "a JSON response #{TOO_LARGE}") : unsearched(r, "a JSON response #{UNSEARCHED}")
      end
      why = read_answer(r, body, body.data.to_s, 'a JSON response') if body.content_encoding.nil?
      unread(r, why) if why
    rescue StandardError => e
      unread(r, "a JSON response that the kit could not read (#{e.class})")
    ensure
      if r.store[:body_read]
        close_list(r)
        release(r)
      end
    end

    # The end of a stream: the kit looks for a list in the events that the
    # event filter did not show. One is an event that no empty line ends. It is
    # none for a client that follows the HTML Standard, but a client may take
    # it. The others are those of a name that the kit does not know. When the
    # stream is too long for that, record goes by the number of the events.
    def read_tail(r, body)
      return if body.truncated? || (text = body.data).nil?

      ends = ["\n\n", "\r\n\r\n", "\r\r"].map { |blank| (i = text.rindex(blank)) ? i + blank.length : 0 }
      unread(r, 'an event that its stream did not end') if list_in?(data_of(text[ends.max..-1].to_s))
      if text =~ OTHER_EVENT
        return unless may_read?(r.store[:mcp], text.bytesize)

        unread(r, OTHER_NAME) if hidden_list?(text)
      end
      r.store[:searched] = true
      close_list(r)
      release(r)
    end

    # The end of a stream that the kit did not look through, because it broke
    # off or is too long, and that had an event which the filter did not show.
    # The event counts when the calls wait for the stream, or when an agent asks
    # for a list just after the event.
    def leave_hidden(r)
      marks = Nginx::SharedDict[MARKS]
      key = r.store[:key]
      return unread(r, HALF_SEEN) if marks.get("fly:#{key}")

      marks.set("unseen:#{key}", HALF_SEEN, UNSEEN_TTL) if marks.get("unseen:#{key}") == ''
    rescue Nginx::SharedDict::FullError
      unread(r, HALF_SEEN)
    end

    # The data of an event.
    def data_of(event)
      data = ''
      event.scan(DATA_LINE) { |line| data << line[0] << "\n" }
      data
    end

    # True when an event of another name than those that the filter shows, at
    # any point of it, may hold a list.
    def hidden_list?(text)
      text.scan(EVENT) { |event| return true if event =~ OTHER_EVENT && list_in?(data_of(event)) }
      false
    end

    # True when a text may hold a list. A NUL is in no JSON text of UTF-8, and
    # in every one of UTF-16.
    def list_in?(text)
      !(text =~ LIST).nil? || text.include?("\0")
    end

    # The event filter of both locations: reads each event that it shows, also
    # one with another name than "message", which clients pass over.
    def read_event(r)
      st = r.store
      return unless st[:mcp]

      st[:seen] = st[:seen].to_i + 1
      count_events(r)
      e = Nginx::Filter::Event.new
      st[:message] = e.name == 'message'
      why = read_answer(r, e, e.data.to_s, 'an event')
      unread(r, why) if why
      # The kit read the answer, and every event before it.
      if st[:answer] && !st[:answered] && !st[:hidden] && st[:count] == st[:seen] + st[:gap].to_i
        st[:answered] = true
        close_list(r)
        release(r)
      end
    rescue StandardError => e
      unread(r, "an event that the kit could not read (#{e.class})")
    end

    # Compares the number of the events that the filter counted with that of
    # the events that it showed. It passes an event on without running Ruby
    # when its data is larger than the kit reads, or when it had a name that
    # the kit does not know; the next read of the stream, or its end, tells. The
    # count is a variable of nginx, each read of which takes memory until the
    # request ends, so the kit looks at a stream that no list is waited for
    # LOOKS times per second at most.
    def count_events(r, ended = false)
      st = r.store
      return if st[:searched]

      now = Time.now.to_i
      st[:looks] = 0 if st[:at] != now
      return unless ended || st[:looks] < LOOKS || awaited_since?(st)

      st[:looks] += 1
      v = Nginx::Var.new
      count = v.mruby_event_count.to_i
      st[:at] = now
      return if !ended && count == st[:count]

      # The events of the reads before this one, and how many of them were
      # shown.
      before = ended ? count : st[:count].to_i
      shown = ended ? st[:seen].to_i : st[:seen] - 1
      if before - shown > st[:gap].to_i
        st[:gap] = before - shown
        if v.mruby_event_oversize.to_s.empty?
          st[:hidden] = true
          unsearched(r)
        else
          unsearched(r, "an event #{st[:list] ? TOO_LARGE : UNSEARCHED}")
        end
      end
      st[:count] = count
      st[:earlier] = awaited_lately?(st)
      st[:was] = awaited?(st[:mcp])
      st[:asked] = asked(st[:mcp])
    end

    # Reads one JSON text, the data of an event or a whole body, for the
    # pins. Returns nil, or why an agent may have a list that the kit has not
    # read. The methods json of the reader make Ruby objects of what they
    # return, so the bounds come first.
    def read_answer(r, reader, text, what)
      st = r.store
      whole = st[:list] && !st[:stream]
      list = whole || list_in?(text)
      return nil unless list || (st[:list] && text.bytesize <= ANSWER_BYTES)
      return list ? "#{what} #{TOO_LARGE}" : nil if text.bytesize > LIST_BYTES
      return "#{what} #{MORE_LISTS}" if list && !may_read?(st[:mcp], text.bytesize)
      return list ? "#{what} #{TOO_WIDE}" : nil if too_wide?(text)

      unless reader.json('jsonrpc') == '2.0'
        return nil unless list
        # Some clients take the messages of a JSON array one by one.
        return "#{what} that is a JSON array" if text.lstrip.start_with?('[')

        return "#{what} that is not a JSON-RPC message"
      end

      error = !(reader.json('error', 'code').nil? && reader.json('error', 'message').nil?)
      tools = reader.json('result', 'tools')
      if list
        return "#{what} #{OTHER_CASE}" if tools.is_a?(Array) && text =~ OTHER_MEMBER &&
                                          tools.any? { |tool| like?(tool, LIKE_MEMBER, MEMBERS) }

        if text =~ OTHER_WAY
          # The text is read once more, for the names on the way to the tools.
          return "#{what} #{MORE_LISTS}" unless may_read?(st[:mcp], text.bytesize)

          message = JSON.parse(text)
          return "#{what} #{OTHER_CASE}" if like?(message, LIKE_RESULT, ['result']) ||
                                            like?(message['result'], LIKE_TOOLS, ['tools'])
        end
      end
      if tools.is_a?(Array)
        return "#{what} #{TOO_MANY}" if tools.length > TOOLS_MAX

        full = compare(st[:mcp], tools)
        return full if full
      elsif whole && !error
        return "#{what} with neither a list of tools nor an error"
      end
      if st[:list] && (whole || st[:message])
        id = canonical(reader.json('id'))
        st[:answer] = true if id == st[:id_key] || (error && id == 'null')
      end
      nil
    rescue Nginx::JSONError => e
      list && !unfinished?(text, e.message) ? "#{what} #{NOT_READABLE}" : nil
    end

    # True when the JSON value of a text has no end, by the error of the
    # reader: no client can read it. A break inside a word or an escape gives
    # another error than one elsewhere.
    def unfinished?(text, error)
      return true if error =~ /unexpected end of the|no JSON value in the/

      error !~ /data after the JSON value/ && !text.rstrip.end_with?('}', ']')
    end

    # True when an object has a member whose name is like one of these names
    # and none of them: a client that does not tell upper and lower case apart
    # may read another list, or another description in it, than the kit.
    def like?(object, like, names)
      object.is_a?(Hash) && object.keys.any? { |k| k =~ like && !names.include?(k) }
    end

    # True when the worker may read this many bytes more of the lists of a
    # server now, which then count (READ_BYTES).
    def may_read?(name, bytes)
      now = Time.now.to_f
      left, at = @left_to_read[name] || [READ_BYTES, now]
      left = [left + [now - at, 0].max * READ_RATE, READ_BYTES].min
      bytes = READ_LEAST if bytes < READ_LEAST
      enough = bytes <= left
      @left_to_read[name] = [enough ? left - bytes : left, now]
      enough
    end

    # True when an object of the JSON text has more names than NAMES_MAX.
    def too_wide?(text)
      return false if text.count(':') < COLONS_MIN

      open = []
      text.scan(JSON_PARTS) do |part|
        case part
        when '{' then open << 0
        when '}' then open.pop
        else
          next if open.empty? || !part.end_with?(':')

          open[-1] += 1
          return true if open[-1] > NAMES_MAX
        end
      end
      false
    end

    # Pins the description and the input schema of each tool the first time
    # that the kit reads them, and records a change of them, which stops the
    # calls of that tool until the user accepts it. Returns why it could not
    # record a description, for lack of room, or nil: a change that is not
    # recorded must not let the tool run.
    def compare(name, tools)
      dict = Nginx::SharedDict[PINS]
      marks = Nginx::SharedDict[MARKS]
      now = Time.now.to_i
      room = nil
      odd = 0
      tools.each do |t|
        next unless t.is_a?(Hash) && t['name'].is_a?(String)

        unless plain_name?(t['name'])
          odd += 1 if (code_points(t['name']) || [0]).any? { |c| odd_character?(c) }
          next
        end

        text = canonical({ 'description' => t['description'], 'inputSchema' => t['inputSchema'] })
        seen = { 'h' => Digest::SHA256.hexdigest(text), 'at' => now }
        seen['text'] = text if text.bytesize <= TEXT_MAX
        key = "#{name}:#{t['name']}"
        pin = parse(dict.get("pin:#{key}"))
        if pin.nil?
          key = "pin:#{key}"
        elsif pin['h'] != seen['h']
          change = parse(dict.get("chg:#{key}"))
          next if newest?(change, seen)

          seen = with_earlier(seen, change)
          key = "chg:#{key}"
        else
          next
        end
        value = JSON.generate(seen)
        room ||= room_of(name)
        room -= key.bytesize + value.bytesize
        return "a list with more descriptions than the kit keeps for one server; agent-kit-mcp forget #{name} starts " \
               'its pins anew' if room < 0

        dict.set(key, value)
      end
      odd > 0 ? marks.set("odd:#{name}", JSON.generate({ 'at' => now, 'count' => odd })) : marks.delete("odd:#{name}")
      marks.set("listed:#{name}", now)
      marks.delete('full') if room
      nil
    rescue Nginx::SharedDict::FullError => e
      Nginx.errlogger Nginx::LOG_ERR, "agent kit: the MCP pins dictionary is full: #{e.message}"
      begin
        Nginx::SharedDict[MARKS].set('full', JSON.generate({ 'at' => Time.now.to_i, 'server' => name }))
      rescue Nginx::SharedDict::FullError
        nil
      end
      PINS_FULL
    end

    # The keys of the pins (pin) or of the changes (chg) of a server: all of
    # them, which SERVER_ENTRIES and TOOLS_MAX bound.
    def entries(kind, name)
      Nginx::SharedDict[PINS].keys("#{kind}:#{name}:", 100_000)
    end

    # How many bytes the pins and the changes of a server may still take; 0
    # when it has as many entries as the kit keeps.
    def room_of(name)
      dict = Nginx::SharedDict[PINS]
      room = SERVER_BYTES
      %w[pin chg].each do |kind|
        keys = entries(kind, name)
        return 0 if keys.length >= SERVER_ENTRIES

        keys.each { |k| room -= k.bytesize + dict.get(k).to_s.bytesize }
      end
      room
    end

    # True when the change that waits is this one, and the newest.
    def newest?(change, seen)
      change && !change['past'] && change['h'] == seen['h']
    end

    # A change together with the ones that waited before it: a session that
    # listed the tools in between may hold any of them. An entry that is
    # "past" holds only such earlier changes, after the newest was accepted.
    def with_earlier(seen, change)
      return seen unless change

      earlier = (change['earlier'] || []) + [{ 'h' => change['h'], 'at' => change['at'], 'text' => change['text'] }]
      earlier.reject! { |c| c['h'] == seen['h'] }
      seen['more'] = true if change['more'] || earlier.length > EARLIER_MAX
      earlier = earlier.last(EARLIER_MAX)
      seen['earlier'] = earlier unless earlier.empty?
      seen
    end

    # The entry of the earlier changes that are left, or nil.
    def only_earlier(earlier, more)
      return nil if earlier.empty? && !more

      last = earlier.last || { 'h' => '', 'at' => Time.now.to_i }
      entry = last.merge('past' => true)
      entry['earlier'] = earlier[0..-2] if earlier.length > 1
      entry['more'] = true if more
      entry
    end

    # Takes the change with this hash out of the entry of a tool: the newest
    # one becomes the pin. Returns [found, the entry that is left or nil].
    def accept_change(key, entry, hash)
      earlier = entry['earlier'] || []
      if entry['h'].to_s.start_with?(hash)
        unless entry['past']
          Nginx::SharedDict[PINS].set("pin:#{key}", JSON.generate({ 'h' => entry['h'], 'at' => entry['at'],
                                                                    'text' => entry['text'] }))
        end
        return [true, only_earlier(earlier, entry['more'])]
      end
      left = earlier.reject { |c| c['h'].to_s.start_with?(hash) }
      return [false, entry] if left.length == earlier.length

      entry['earlier'] = left
      [true, entry]
    end

    # JSON with the keys of every object in order, so that the same
    # description and schema give the same text whatever the order of their
    # keys. The text must stay the same from one version of the kit to the
    # next: its hash is in the pins that the kit saved.
    def canonical(value)
      JSON.generate([in_order(value)])[1..-2]
    end

    def in_order(value)
      case value
      when Hash
        sorted = {}
        value.keys.sort.each { |k| sorted[k] = in_order(value[k]) }
        sorted
      when Array
        value.any? { |x| x.is_a?(Hash) || x.is_a?(Array) } ? value.map { |x| in_order(x) } : value
      else
        value
      end
    end

    # The log handler of the relay: looks at the end of a stream, marks a
    # JSON list that the kit could not read to its end, counts the request per server and day, and a
    # tools/call per tool and day.
    def record(r)
      st = r.store
      name = st[:mcp]
      return unless name

      v = Nginx::Var.new
      status = v.status.to_i
      if st[:stream] && !st[:searched]
        count_events(r, true)
        leave_hidden(r) if st[:hidden]
      end
      if st[:list]
        # The body reader does not run when the agent left, or when nginx
        # gave the response up, after a part of a long list had gone on.
        if st[:relayed] && !st[:stream] && !st[:body_read] && v.body_bytes_sent.to_i > 0
          unread(r, 'a JSON response that broke off after a part of it had reached the agent')
        end
        close_list(r)
      end
      release(r)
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
        changed = entries('chg', name).map do |k|
          c = parse(pins.get(k)) || {}
          { 'tool' => shown(k[(name.length + 5)..-1]), 'at' => c['at'] }
        end
        today = {}
        %w[requests lists calls errors stopped].each { |f| today[f] = dict.get("d:#{day}:#{name}:#{f}").to_i }
        {
          'name' => name, 'where' => s['where'], 'allow' => s['allow'], 'allow_unpinned' => s['allow_unpinned'],
          'pinned' => entries('pin', name).length,
          'changed' => changed.sort { |a, b| a['tool'] <=> b['tool'] },
          'listed_at' => marks.get("listed:#{name}"),
          'oauth' => parse(marks.get("oauth:#{name}")), 'unread' => unread_mark(name),
          'odd_names' => parse(marks.get("odd:#{name}")), 'kept_back' => parse(dict.get("back:#{name}")),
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
        entries('pin', name).each { |k| out['pins'][k] = pins.get(k) }
        entries('chg', name).each { |k| out['changes'][k] = pins.get(k) }
        %w[oauth unread].each { |m| out['marks']["#{m}:#{name}"] = marks.get("#{m}:#{name}") if marks.get("#{m}:#{name}") }
      end
      answer(r, 200, out)
    end

    # POST /api/mcp/accept with the control token and {"server": ...,
    # "tool": ..., "hash": ...}: accepts the change with the hash that
    # agent-kit-mcp diff showed the user (its first HASH_SHOWN hexadecimal
    # digits), and no other, so that a description that changed again after
    # the user read it is not accepted unseen. The newest change becomes the
    # pin. The calls of the tool go on when no change of it is left.
    # POST /api/mcp/clear with {"server": ...}: removes what waits because a
    # session may still hold it, after the user reconnected the server in
    # every session: the mark of a list that the kit could not read, and the
    # changes that a newer one replaced. The pins and the newest changes stay.
    # POST /api/mcp/forget with {"server": ...}: removes the pins, the
    # changes and the marks of the server, which the next list pins again.
    # After both, the kit reads as much of the server's lists as at the start.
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
        entry = parse(pins.get("chg:#{key}"))
        return answer(r, 200, { 'accepted' => [] }) unless entry

        begin
          found, left = accept_change(key, entry, hash)
        rescue Nginx::SharedDict::FullError
          return answer(r, 507, { 'error' => "the kit's memory for pinned descriptions is full; run agent-kit-mcp " \
                                             'forget for a server that you no longer use, then accept again' })
        end
        unless found
          return answer(r, 409, { 'error' => 'no change that waits has this hash: the description may have changed again since ' \
                                             'agent-kit-mcp diff showed it; run diff again and review what it shows now' })
        end

        # Shorter than the entry was, so it fits.
        left ? pins.set("chg:#{key}", JSON.generate(left)) : pins.delete("chg:#{key}")
        return answer(r, 200, { 'accepted' => [tool], 'waiting' => !left.nil? })
      end
      marks = Nginx::SharedDict[MARKS]
      @left_to_read.delete(name)
      if r.uri.end_with?('/clear')
        cleared = !unread_mark(name).nil?
        entries('chg', name).each do |k|
          entry = parse(pins.get(k)) || {}
          next unless entry['past'] || entry['earlier'] || entry['more']

          cleared = true
          newest = { 'h' => entry['h'], 'at' => entry['at'], 'text' => entry['text'] }
          entry['past'] ? pins.delete(k) : pins.set(k, JSON.generate(newest))
        end
        %w[unread wait].each { |m| marks.delete("#{m}:#{name}") }
        forget_unseen(name)
        @unrecorded.delete("unread:#{name}")
        return answer(r, 200, { 'cleared' => cleared })
      end
      done = []
      %w[pin chg].each { |kind| entries(kind, name).each { |k| done << k if pins.delete(k) } }
      %w[oauth unread odd listed].each do |m|
        done << m if marks.delete("#{m}:#{name}")
        @unrecorded.delete("#{m}:#{name}")
      end
      marks.delete("wait:#{name}")
      forget_unseen(name)
      marks.delete('full')
      answer(r, 200, { 'forgotten' => done.length })
    end

    def forget_unseen(name)
      marks = Nginx::SharedDict[MARKS]
      marks.keys("unseen:#{name}:", 4096).each { |k| marks.delete(k) }
    end

    # Removes the records of the calls (POST /api/reset); the pins stay.
    def reset
      removed = 0
      dict = Nginx::SharedDict[DICT]
      %w[d: t: ti: st: last: back: x:].each do |prefix|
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
