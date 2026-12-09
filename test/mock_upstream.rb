# frozen_string_literal: true

# Mock providers for the tests (CRuby 3.0 or later, standard library only).
# Port 9001 answers like the Anthropic Messages API, port 9002 like the
# OpenAI Responses API, port 9003 like the Gemini API (generateContent and
# streamGenerateContent), with output that depends only on the request, so
# that a test can compare a stream byte for byte. No real provider is
# called. The approach follows test/soak/mock_llm.rb of ngx_mruby.
#
#   ruby test/mock_upstream.rb [--anthropic-port 9001] [--openai-port 9002] [--gemini-port 9003]
#
# Each answer tells the test what the mock received, in response headers:
#   x-mock-provider        anthropic, openai or gemini
#   x-mock-x-api-key       the x-api-key header that arrived, or "-"
#   x-mock-x-goog-api-key  the x-goog-api-key header that arrived, or "-"
#   x-mock-query           the query string that arrived, or "-"
#   x-mock-authorization   the Authorization header that arrived, or "-"
#   x-mock-body-sha256     SHA-256 of the request body that arrived
#   x-mock-accept-encoding the Accept-Encoding that arrived, or "-"
#   x-mock-session-id      the session header of the API that arrived, or "-"
# and access-control-allow-origin: *, which the proxy must not pass on.
#
# Request headers that shape an answer:
#   x-mock-events N         text deltas of a stream [3]
#   x-mock-delay-ms MS      a pause before each event after the first [0]
#   x-mock-input N          input tokens of the usage [11]
#   x-mock-cache-read N     tokens read from the prompt cache [0]
#   x-mock-cache-write N    tokens written to the prompt cache [0]
#   x-mock-thoughts N       thought tokens of the Gemini API [0]
#   x-mock-tool-prompt N    tool-use prompt tokens of the Gemini API [0]
#   x-mock-status CODE      answer this status with an error body
#
# Paths: POST /v1/messages (stream or not), POST /v1/messages/count_tokens,
# HEAD or GET /api/hello, GET /v1/models, POST /v1/responses (stream or
# not); on the Gemini port, POST /v1beta/models/<model>:streamGenerateContent
# (an SSE stream whose events have no name, each with the usage so far, the
# last with the final usage, separated by CRLF as the Gemini API does) and
# POST /v1beta/models/<model>:generateContent. Anything else: 404.

require 'digest'
require 'json'
require 'socket'

module MockUpstream
  TEXT = 'mock-text '

  module_function

  def main(argv)
    ports = { anthropic: 9001, openai: 9002, gemini: 9003 }
    until argv.empty?
      case argv.shift
      when '--anthropic-port' then ports[:anthropic] = Integer(argv.shift)
      when '--openai-port' then ports[:openai] = Integer(argv.shift)
      when '--gemini-port' then ports[:gemini] = Integer(argv.shift)
      else abort 'usage: mock_upstream.rb [--anthropic-port N] [--openai-port N] [--gemini-port N]'
      end
    end
    threads = ports.map do |provider, port|
      server = TCPServer.new('0.0.0.0', port)
      warn "mock #{provider} listening on #{port}"
      Thread.new { accept_loop(server, provider) }
    end
    threads.each(&:join)
  end

  def accept_loop(server, provider)
    loop do
      client = server.accept
      Thread.new(client) { |c| serve(c, provider) }
    end
  end

  # Reads requests from one keep-alive connection until the other side
  # closes it.
  def serve(io, provider)
    loop do
      request = read_request(io)
      break unless request

      answer(io, provider, request)
      break if request[:headers]['connection'].to_s.downcase == 'close'
    end
  rescue Errno::ECONNRESET, Errno::EPIPE, IOError
    nil
  ensure
    io.close unless io.closed?
  end

  def read_request(io)
    line = io.gets("\r\n")
    return nil unless line

    method, target, = line.split(' ', 3)
    headers = {}
    while (h = io.gets("\r\n")) && h != "\r\n"
      name, value = h.split(':', 2)
      headers[name.strip.downcase] = value.to_s.strip
    end
    body = +''
    if headers['transfer-encoding'].to_s.downcase == 'chunked'
      loop do
        size = io.gets("\r\n").to_i(16)
        if size.zero?
          io.gets("\r\n")
          break
        end
        body << io.read(size)
        io.read(2)
      end
    elsif headers['content-length']
      body = io.read(headers['content-length'].to_i)
    end
    path, query = target.split('?', 2)
    { method: method, path: path, query: query, headers: headers, body: body }
  end

  def echo_headers(provider, request)
    h = request[:headers]
    {
      'x-mock-provider' => provider.to_s,
      'x-mock-x-api-key' => h['x-api-key'] || '-',
      'x-mock-x-goog-api-key' => h['x-goog-api-key'] || '-',
      'x-mock-query' => request[:query] || '-',
      'x-mock-authorization' => h['authorization'] || '-',
      'x-mock-body-sha256' => Digest::SHA256.hexdigest(request[:body]),
      'x-mock-accept-encoding' => h['accept-encoding'] || '-',
      'x-mock-session-id' => h[{ anthropic: 'x-claude-code-session-id', openai: 'session-id' }[provider].to_s] || '-',
      'access-control-allow-origin' => '*'
    }
  end

  def answer(io, provider, request)
    extra = echo_headers(provider, request)
    h = request[:headers]
    if (status = h['x-mock-status'])
      return write_json(io, status.to_i, error_body(provider, status.to_i), extra)
    end

    key = [request[:method], request[:path]]
    case provider
    when :gemini
      m = request[:path].match(%r{\A/v1beta/models/([^/:]+):(streamGenerateContent|generateContent)\z})
      if request[:method] == 'POST' && m
        gemini(io, request, extra, m[1], m[2] == 'streamGenerateContent')
      else
        write_json(io, 404, error_body(provider, 404), extra)
      end
    when :anthropic
      case key
      when %w[POST /v1/messages] then messages(io, request, extra)
      when %w[POST /v1/messages/count_tokens] then write_json(io, 200, { 'input_tokens' => input_tokens(h) }, extra)
      when %w[HEAD /api/hello], %w[GET /api/hello] then write_head(io, 200, extra, request[:method] == 'HEAD')
      when %w[GET /v1/models]
        write_json(io, 200, { 'data' => [{ 'type' => 'model', 'id' => 'mock-claude', 'display_name' => 'Mock',
                                           'created_at' => '2026-12-01T00:00:00Z' }], 'has_more' => false }, extra)
      else write_json(io, 404, error_body(provider, 404), extra)
      end
    else
      case key
      when %w[POST /v1/responses] then responses(io, request, extra)
      when %w[GET /v1/models]
        write_json(io, 200, { 'object' => 'list', 'data' => [{ 'id' => 'mock-gpt', 'object' => 'model' }] }, extra)
      else write_json(io, 404, error_body(provider, 404), extra)
      end
    end
  end

  def error_body(provider, status)
    if provider == :gemini
      { 'error' => { 'code' => status, 'message' => "mock status #{status}", 'status' => 'UNAVAILABLE' } }
    elsif provider == :anthropic
      { 'type' => 'error', 'error' => { 'type' => 'api_error', 'message' => "mock status #{status}" } }
    else
      { 'error' => { 'message' => "mock status #{status}", 'type' => 'server_error', 'param' => nil, 'code' => nil } }
    end
  end

  def input_tokens(h)
    (h['x-mock-input'] || 11).to_i
  end

  def number(h, name)
    h[name].to_i
  end

  def parse(body)
    j = JSON.parse(body)
    j.is_a?(Hash) ? j : {}
  rescue JSON::ParserError
    {}
  end

  def messages(io, request, extra)
    h = request[:headers]
    req = parse(request[:body])
    model = req['model'].is_a?(String) ? req['model'] : 'mock-claude'
    n = (h['x-mock-events'] || 3).to_i
    usage = { 'input_tokens' => input_tokens(h), 'output_tokens' => 1 }
    usage['cache_creation_input_tokens'] = number(h, 'x-mock-cache-write') if h['x-mock-cache-write']
    usage['cache_read_input_tokens'] = number(h, 'x-mock-cache-read') if h['x-mock-cache-read']
    unless req['stream'] == true
      body = { 'id' => 'msg_mock', 'type' => 'message', 'role' => 'assistant', 'model' => model,
               'content' => [{ 'type' => 'text', 'text' => TEXT * n }], 'stop_reason' => 'end_turn',
               'usage' => usage.merge('output_tokens' => n) }
      return write_json(io, 200, body, extra)
    end

    events = []
    events << ['message_start', { 'type' => 'message_start',
                                  'message' => { 'id' => 'msg_mock', 'type' => 'message', 'role' => 'assistant',
                                                 'model' => model, 'content' => [], 'stop_reason' => nil,
                                                 'usage' => usage } }]
    events << ['content_block_start', { 'type' => 'content_block_start', 'index' => 0,
                                        'content_block' => { 'type' => 'text', 'text' => '' } }]
    n.times do
      events << ['content_block_delta', { 'type' => 'content_block_delta', 'index' => 0,
                                          'delta' => { 'type' => 'text_delta', 'text' => TEXT } }]
    end
    events << ['content_block_stop', { 'type' => 'content_block_stop', 'index' => 0 }]
    events << ['message_delta', { 'type' => 'message_delta', 'delta' => { 'stop_reason' => 'end_turn' },
                                  'usage' => { 'output_tokens' => n } }]
    events << ['message_stop', { 'type' => 'message_stop' }]
    write_stream(io, events, extra, h)
  end

  def responses(io, request, extra)
    h = request[:headers]
    req = parse(request[:body])
    model = req['model'].is_a?(String) ? req['model'] : 'mock-gpt'
    n = (h['x-mock-events'] || 3).to_i
    read = number(h, 'x-mock-cache-read')
    write = number(h, 'x-mock-cache-write')
    details = { 'cached_tokens' => read }
    details['cache_write_tokens'] = write if h['x-mock-cache-write']
    usage = { 'input_tokens' => input_tokens(h) + read + write, 'input_tokens_details' => details,
              'output_tokens' => n, 'output_tokens_details' => { 'reasoning_tokens' => 0 },
              'total_tokens' => input_tokens(h) + read + write + n }
    response = { 'id' => 'resp_mock', 'object' => 'response', 'created_at' => 1_796_000_000, 'model' => model,
                 'status' => 'completed',
                 'output' => [{ 'type' => 'message', 'id' => 'msg_mock', 'status' => 'completed', 'role' => 'assistant',
                                'content' => [{ 'type' => 'output_text', 'text' => TEXT * n, 'annotations' => [] }] }],
                 'usage' => usage }
    return write_json(io, 200, response, extra) unless req['stream'] == true

    seq = -1
    events = []
    events << ['response.created', { 'type' => 'response.created', 'sequence_number' => (seq += 1),
                                     'response' => response.merge('status' => 'in_progress', 'output' => [],
                                                                  'usage' => nil) }]
    n.times do
      events << ['response.output_text.delta', { 'type' => 'response.output_text.delta', 'sequence_number' => (seq += 1),
                                                 'item_id' => 'msg_mock', 'output_index' => 0, 'content_index' => 0,
                                                 'delta' => TEXT }]
    end
    events << ['response.completed', { 'type' => 'response.completed', 'sequence_number' => (seq += 1),
                                       'response' => response }]
    write_stream(io, events, extra, h)
  end

  # The Gemini API: the usage of every event is the usage so far; the
  # prompt's count includes the cached tokens, and the total is the prompt,
  # the tool-use prompt, the thoughts and the candidates together.
  def gemini(io, request, extra, model, stream)
    h = request[:headers]
    n = (h['x-mock-events'] || 3).to_i
    cached = number(h, 'x-mock-cache-read')
    prompt = input_tokens(h) + cached
    thoughts = number(h, 'x-mock-thoughts')
    tool_prompt = number(h, 'x-mock-tool-prompt')
    version = "#{model}-mock-001"
    usage = lambda do |candidates, final|
      u = { 'promptTokenCount' => prompt }
      u['cachedContentTokenCount'] = cached if cached.positive?
      u['toolUsePromptTokenCount'] = tool_prompt if tool_prompt.positive?
      if final
        u['candidatesTokenCount'] = candidates
        u['thoughtsTokenCount'] = thoughts if thoughts.positive?
      end
      u['totalTokenCount'] = prompt + tool_prompt + (final ? candidates + thoughts : 0)
      u
    end
    chunk = lambda do |text, final|
      candidate = { 'content' => { 'parts' => [{ 'text' => text }], 'role' => 'model' }, 'index' => 0 }
      candidate['finishReason'] = 'STOP' if final
      { 'candidates' => [candidate], 'usageMetadata' => usage.call(n, final), 'modelVersion' => version,
        'responseId' => 'mock-response-id' }
    end
    return write_json(io, 200, chunk.call(TEXT * n, true), extra) unless stream

    events = Array.new(n) { |i| [nil, chunk.call(TEXT, i == n - 1)] }
    write_stream(io, events, extra, h, "\r\n")
  end

  def head(status, headers)
    reason = { 200 => 'OK', 404 => 'Not Found' }[status] || 'Status'
    "HTTP/1.1 #{status} #{reason}\r\n" + headers.map { |k, v| "#{k}: #{v}\r\n" }.join + "\r\n"
  end

  def write_json(io, status, body, extra)
    data = JSON.generate(body)
    io.write(head(status, extra.merge('content-type' => 'application/json', 'content-length' => data.bytesize.to_s)) + data)
  end

  def write_head(io, status, extra, head_only)
    io.write(head(status, extra.merge('content-type' => 'text/plain', 'content-length' => head_only ? '0' : '3')))
    io.write("ok\n") unless head_only
  end

  # One chunk per event; a pause before each event after the first when the
  # request asks for one.
  def write_stream(io, events, extra, h, eol = "\n")
    delay = h['x-mock-delay-ms'].to_i / 1000.0
    io.write(head(200, extra.merge('content-type' => 'text/event-stream', 'cache-control' => 'no-cache',
                                   'transfer-encoding' => 'chunked')))
    events.each_with_index do |(name, data), i|
      sleep delay if i.positive? && delay.positive?
      chunk = (name ? "event: #{name}#{eol}" : '') + "data: #{JSON.generate(data)}#{eol}#{eol}"
      io.write("#{chunk.bytesize.to_s(16)}\r\n#{chunk}\r\n")
      io.flush
    end
    io.write("0\r\n\r\n")
  end
end

MockUpstream.main(ARGV) if $PROGRAM_NAME == __FILE__
