# The Anthropic Messages API (Claude Code's model traffic). nginx.conf runs
# this file once, after kit.rb.
module Kit
  module Anthropic
    NAME = 'anthropic'
    # The variables of the upstreams file that name the provider's upstream
    # block (with its scheme) and its host.
    ORIGIN_VARIABLE = :kit_anthropic_origin
    HOST_VARIABLE = :kit_anthropic_host
    # Claude Code names its session in this header, the same for every
    # request of the session (Claude Code gateway compatibility guide).
    SESSION_HEADER = 'x-claude-code-session-id'
    ERROR_TYPES = { 400 => 'invalid_request_error', 401 => 'authentication_error', 403 => 'permission_error',
                    404 => 'not_found_error', 429 => 'rate_limit_error' }.freeze

    module_function

    def api_name(uri)
      uri == '/v1/messages/count_tokens' ? 'messages.count_tokens' : (uri == '/v1/models' ? 'models' : 'messages')
    end

    # The kind of credential that the request carries:
    #
    # - :oauth when anthropic-beta has an OAuth capability (a value that
    #   starts with "oauth-", in any copy of the header), which Claude Code
    #   adds when it authenticates with a claude.ai sign-in; when the
    #   request has chatgpt-account-id, the mark of a ChatGPT sign-in; or
    #   when the credential is an OAuth access token (sk-ant-oat...);
    # - :none without x-api-key and without a Bearer token;
    # - :api_key when the one credential (x-api-key, or a Bearer token, or
    #   both with the same value, as Claude Code's apiKeyHelper sends it)
    #   has the form of an Anthropic API key, sk-ant-api..., the form that
    #   Claude Code itself checks for;
    # - :other for anything else: two different credentials, an
    #   Authorization header that is not a Bearer token, a credential header
    #   that came twice, an Admin API key, a key of another provider.
    def classify(headers)
      return :oauth if Kit.oauth_beta?(headers) || Kit.chatgpt_account?(headers)
      return :other if Kit.repeated?(headers, 'x-api-key') || Kit.repeated?(headers, 'Authorization')

      key = Kit.header(headers, 'x-api-key').strip
      authorization = Kit.header(headers, 'Authorization')
      token = Kit.bearer(authorization)
      return :other if !authorization.empty? && token.nil?

      given = []
      given << key unless key.empty?
      given << token if token
      return :none if given.empty?
      return :other if given.length == 2 && given[0] != given[1]

      credential = given[0]
      return :oauth if credential.start_with?('sk-ant-oat')
      return :api_key if credential.start_with?('sk-ant-api')

      :other
    end

    # The message of a 401. A sign-in is named by the mark that the request
    # carries: chatgpt-account-id is Codex's ChatGPT sign-in, anything else
    # a claude.ai sign-in.
    def refusal(kind, headers)
      case kind
      when :oauth
        if Kit.chatgpt_account?(headers) && !Kit.oauth_beta?(headers)
          return 'this path of the local proxy forwards Anthropic API keys only; the request carries a ChatGPT ' \
                 'sign-in (chatgpt-account-id), which the proxy never relays'
        end
        'this local proxy forwards Anthropic API keys only; it does not relay a claude.ai sign-in. ' \
          'Set ANTHROPIC_API_KEY (billed per token), or remove ANTHROPIC_BASE_URL to use your subscription directly'
      when :none
        'no API key: set ANTHROPIC_API_KEY for requests through this local proxy (billed per token)'
      else
        'the credential is not an Anthropic API key; this local proxy forwards Anthropic API keys only'
      end
    end

    # The error format of the Messages API.
    def error_body(status, message)
      { 'type' => 'error', 'error' => { 'type' => ERROR_TYPES[status] || 'api_error', 'message' => message } }
    end

    # message_start carries the model and the usage at the start, and
    # message_delta the usage so far: a later value replaces an earlier
    # one. The Messages API counts the tokens written to the prompt cache
    # and those read from it apart from input_tokens.
    def read_usage(e, store)
      if e.name == 'message_start'
        message = e.json('message')
        return unless message.is_a?(Hash)

        store[:model] = message['model'] if message['model'].is_a?(String)
        usage = message['usage']
      else
        usage = e.json('usage')
      end
      return unless usage.is_a?(Hash)

      store[:input_tokens] = usage['input_tokens'] if usage['input_tokens'].is_a?(Integer)
      store[:output_tokens] = usage['output_tokens'] if usage['output_tokens'].is_a?(Integer)
      store[:cache_write_tokens] = usage['cache_creation_input_tokens'] if usage['cache_creation_input_tokens'].is_a?(Integer)
      store[:cache_read_tokens] = usage['cache_read_input_tokens'] if usage['cache_read_input_tokens'].is_a?(Integer)
    end
  end
end
