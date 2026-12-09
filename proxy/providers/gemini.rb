# The Gemini API (generateContent and streamGenerateContent of the Gemini
# Developer API), which Antigravity CLI calls in its API key mode
# ("modelProvider": "gemini" with GEMINI_API_KEY, and GOOGLE_GEMINI_BASE_URL
# pointing at the kit). nginx.conf runs this file once, after kit.rb.
module Kit
  module Gemini
    NAME = 'gemini'
    ORIGIN_VARIABLE = :kit_gemini_origin
    HOST_VARIABLE = :kit_gemini_host
    # The Gemini API has no header that names an agent's session, and the
    # requests of Antigravity CLI that the kit has seen carry none: they
    # count under gemini-without-session.
    SESSION_HEADER = nil
    KEY_HEADER = 'x-goog-api-key'
    # The status names of Google's error format (google.rpc.Status).
    STATUS_NAMES = { 400 => 'INVALID_ARGUMENT', 401 => 'UNAUTHENTICATED', 403 => 'PERMISSION_DENIED',
                     404 => 'NOT_FOUND', 429 => 'RESOURCE_EXHAUSTED' }.freeze
    # /v1beta/models/<model>:<method>
    MODEL_PATH = %r{\A/v1beta/models/([^/:]+):([A-Za-z]+)\z}

    module_function

    def api_name(uri)
      m = uri.match(MODEL_PATH)
      return 'gemini' unless m

      case m[2]
      when 'streamGenerateContent' then 'generate_content.stream'
      when 'generateContent' then 'generate_content'
      else 'gemini'
      end
    end

    # The model of the path, until the stream names its version.
    def model_from(uri)
      m = uri.match(MODEL_PATH)
      m ? m[1][0, 96] : nil
    end

    # True when the query string has a parameter named key or $key (after
    # percent-decoding, so %6Bey and %24key too): Google's system
    # parameters take an API key in either query parameter as well as in
    # X-Goog-Api-Key. The kit does not relay a key in a URL: Antigravity CLI
    # sends its key in X-Goog-Api-Key, and a key in a URL ends up in the
    # logs of whatever handles the URL.
    def key_in_query?(args)
      args.to_s.split('&').any? do |pair|
        name = pair.split('=', 2)[0].to_s
        name = name.gsub(/%[0-9A-Fa-f]{2}/) { |m| m[1, 2].to_i(16).chr }
        name = name[1..-1] if name.start_with?('$')
        name.downcase == 'key'
      end
    end

    # The kind of credential that the request carries:
    #
    # - :oauth when anthropic-beta has an OAuth capability or the request has
    #   chatgpt-account-id (the marks of the other providers' sign-ins), or
    #   when it carries a Bearer token in Authorization without an API key:
    #   the Gemini API takes an OAuth access token there, which is a Google
    #   sign-in, not an API key;
    # - :none without X-Goog-Api-Key, without Authorization and without a
    #   key in the query;
    # - :api_key when X-Goog-Api-Key, sent once, holds a value and the
    #   request carries no other credential. Google does not document the
    #   form of a Gemini API key, so the value is not checked, except that a
    #   key of another provider (sk-...) is refused;
    # - :other for anything else: a key in the query parameter key or $key, an
    #   Authorization header beside the key, an x-api-key header, the key
    #   header sent twice.
    def classify(headers, args = nil)
      return :oauth if Kit.oauth_beta?(headers) || Kit.chatgpt_account?(headers)
      return :other if key_in_query?(args)
      return :other unless Kit.header(headers, 'x-api-key').strip.empty?
      return :other if Kit.repeated?(headers, KEY_HEADER) || Kit.repeated?(headers, 'Authorization')

      key = Kit.header(headers, KEY_HEADER).strip
      authorization = Kit.header(headers, 'Authorization')
      unless authorization.empty?
        return :other unless key.empty?

        return Kit.bearer(authorization) ? :oauth : :other
      end
      return :none if key.empty?
      return :other if key.start_with?('sk-')

      :api_key
    end

    def refusal(kind, headers)
      case kind
      when :oauth
        if Kit.oauth_beta?(headers) || Kit.chatgpt_account?(headers)
          return 'this path of the local proxy forwards Gemini API keys only; the request carries the mark of ' \
                 "another provider's sign-in, which the proxy never relays"
        end
        'this local proxy forwards a Gemini API key in X-Goog-Api-Key only; it does not relay a bearer token ' \
          '(a Google sign-in or another OAuth token). Set GEMINI_API_KEY with "modelProvider": "gemini" ' \
          '(billed per token), or unset GOOGLE_GEMINI_BASE_URL to sign in directly'
      when :none
        'no API key: set GEMINI_API_KEY for requests through this local proxy (billed per token)'
      else
        'this local proxy forwards a Gemini API key in the X-Goog-Api-Key header only, with no other ' \
          'credential: not a key in the query parameter key or $key, a second credential header, ' \
          'or a key of another provider'
      end
    end

    # The error format of Google's APIs.
    def error_body(status, message)
      { 'error' => { 'code' => status, 'message' => message, 'status' => STATUS_NAMES[status] || 'UNKNOWN' } }
    end

    # Every event of streamGenerateContent?alt=sse has no event name (so it
    # is a "message" event) and carries modelVersion and the usage so far;
    # the last carries the final usage, so a later value replaces an earlier
    # one. promptTokenCount includes the tokens of cached content
    # (cachedContentTokenCount), and totalTokenCount is the prompt, the
    # tool-use prompt, the thoughts and the candidates together (the
    # UsageMetadata of the API reference). The records keep the cached
    # tokens apart from the input, as for the other providers, and count
    # the thoughts as output, so that the four fields add up to
    # totalTokenCount. The Gemini API reports no tokens written to a cache.
    def read_usage(e, store)
      version, usage = begin
        [e.json('modelVersion'), e.json('usageMetadata')]
      rescue Nginx::JSONError, ArgumentError, RuntimeError
        return
      end
      store[:model] = version[0, 96] if version.is_a?(String) && !version.empty?
      return unless usage.is_a?(Hash)

      prompt = count(usage, 'promptTokenCount')
      cached = count(usage, 'cachedContentTokenCount')
      tool_prompt = count(usage, 'toolUsePromptTokenCount')
      input = prompt - cached
      store[:input_tokens] = (input < 0 ? 0 : input) + tool_prompt
      store[:cache_read_tokens] = cached
      store[:cache_write_tokens] = 0
      store[:output_tokens] = count(usage, 'candidatesTokenCount') + count(usage, 'thoughtsTokenCount')
    end

    def count(usage, field)
      n = usage[field]
      n.is_a?(Integer) && n > 0 ? n : 0
    end
  end
end
