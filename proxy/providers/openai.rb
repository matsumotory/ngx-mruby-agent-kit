# The OpenAI Responses API (Codex's model traffic with a provider of its
# config.toml). nginx.conf runs this file once, after kit.rb.
module Kit
  module OpenAI
    NAME = 'openai'
    ORIGIN_VARIABLE = :kit_openai_origin
    HOST_VARIABLE = :kit_openai_host
    # Codex sends the id of its session in session-id, and of the thread
    # in thread-id (build_session_headers in codex-rs/codex-api of the
    # Codex source, the same in Codex CLI 0.174.0).
    SESSION_HEADER = 'session-id'
    ERROR_CODES = { 400 => 'invalid_request_error', 401 => 'invalid_api_key', 403 => 'permission_denied',
                    404 => 'not_found', 429 => 'rate_limit_exceeded' }.freeze

    module_function

    def api_name(uri)
      uri == '/v1/models' ? 'models' : 'responses'
    end

    # The kind of credential that the request carries:
    #
    # - :oauth when the request has chatgpt-account-id, which Codex sends
    #   with the token of a ChatGPT sign-in; when anthropic-beta has an
    #   OAuth capability, the mark of a claude.ai sign-in; or when the
    #   Bearer token is a JWT (three dot-separated parts starting with eyJ),
    #   the form of the ChatGPT token;
    # - :none without an Authorization header;
    # - :api_key for a Bearer token that starts with "sk-", the form of the
    #   OpenAI API keys (project keys sk-proj-..., service account keys
    #   sk-svcacct-...), except an Admin API key (sk-admin-...) and an
    #   Anthropic key (sk-ant-...);
    # - :other for anything else: an x-api-key header (the OpenAI API does
    #   not read it, and it would carry another provider's key to OpenAI),
    #   an Authorization header that came twice.
    def classify(headers, _args = nil)
      return :oauth if Kit.chatgpt_account?(headers) || Kit.oauth_beta?(headers)
      return :other unless Kit.header(headers, 'x-api-key').strip.empty?
      return :other if Kit.repeated?(headers, 'Authorization')

      authorization = Kit.header(headers, 'Authorization')
      return :none if authorization.empty?

      token = Kit.bearer(authorization)
      return :other unless token
      return :oauth if token.start_with?('eyJ') && token.count('.') == 2
      return :other if token.start_with?('sk-admin-') || token.start_with?('sk-ant-')
      return :api_key if token.start_with?('sk-')

      :other
    end

    # The message of a 401. A sign-in is named by the mark that the request
    # carries: an oauth- value in anthropic-beta is a claude.ai sign-in,
    # anything else Codex's ChatGPT sign-in.
    def refusal(kind, headers)
      case kind
      when :oauth
        if Kit.oauth_beta?(headers) && !Kit.chatgpt_account?(headers)
          return 'this path of the local proxy forwards OpenAI API keys only; the request carries a claude.ai ' \
                 'sign-in (an OAuth capability in anthropic-beta), which the proxy never relays'
        end
        'this local proxy forwards OpenAI API keys only; it does not relay a ChatGPT sign-in. ' \
          'Give the provider of config.toml an API key in env_key (billed per token)'
      when :none
        'no API key: set the variable that env_key of the provider in config.toml names (billed per token)'
      else
        'the credential is not an OpenAI API key; this local proxy forwards OpenAI API keys only'
      end
    end

    # The error format of the OpenAI API.
    def error_body(status, message)
      { 'error' => { 'message' => message, 'type' => status == 429 ? 'rate_limit_error' : 'invalid_request_error',
                     'param' => nil, 'code' => ERROR_CODES[status] } }
    end

    # The terminal event of a Responses stream carries the whole response,
    # with its model and usage. input_tokens counts the cached tokens
    # inside it; the records count the tokens read from the cache and
    # written to it apart, as the Messages API does.
    def read_usage(e, store)
      response = e.json('response')
      return unless response.is_a?(Hash)

      store[:model] = response['model'] if response['model'].is_a?(String)
      usage = response['usage']
      return unless usage.is_a?(Hash)

      input = usage['input_tokens'].is_a?(Integer) ? usage['input_tokens'] : 0
      details = usage['input_tokens_details'].is_a?(Hash) ? usage['input_tokens_details'] : {}
      read = details['cached_tokens'].is_a?(Integer) ? details['cached_tokens'] : 0
      write = details['cache_write_tokens'].is_a?(Integer) ? details['cache_write_tokens'] : 0
      uncached = input - read - write
      store[:input_tokens] = uncached < 0 ? 0 : uncached
      store[:cache_read_tokens] = read
      store[:cache_write_tokens] = write
      store[:output_tokens] = usage['output_tokens'] if usage['output_tokens'].is_a?(Integer)
    end
  end
end
