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
    # The forms of the sign-in tokens (see classify).
    SIGN_IN_PREFIXES = %w[sk-ant-oat sk-ant-sid sk-ant-si-].freeze
    ERROR_TYPES = { 400 => 'invalid_request_error', 401 => 'authentication_error', 403 => 'permission_error',
                    404 => 'not_found_error', 429 => 'rate_limit_error' }.freeze

    module_function

    def api_name(uri)
      uri == '/v1/messages/count_tokens' ? 'messages.count_tokens' : (uri == '/v1/models' ? 'models' : 'messages')
    end

    # The kind of credential that the request carries. The check rests on
    # the marks of a sign-in, which the agents send and their documentation
    # names; the prefix of the credential only helps.
    #
    # - :oauth when anthropic-beta has an OAuth capability (a value that
    #   starts with "oauth-", in any copy of the header), which Claude Code
    #   adds when it authenticates with a claude.ai sign-in (Claude Code
    #   gateway compatibility guide); when the request has
    #   chatgpt-account-id, the mark of a ChatGPT sign-in; or when the
    #   credential has the form of a sign-in token: sk-ant-oat (an OAuth
    #   access token), sk-ant-sid (a claude.ai session key) or sk-ant-si-
    #   (a session access token), the forms that the Claude Code 2.1.221
    #   executable handles as such;
    # - :none without x-api-key and without a Bearer token;
    # - :api_key when the one credential (x-api-key, or a Bearer token, or
    #   both with the same value, as Claude Code's apiKeyHelper sends it)
    #   starts with sk-ant- and is none of the forms above or below. The
    #   Console issues keys that start with sk-ant-api and keys that start
    #   with sk-ant-usr-; Anthropic's pages show a Developer API key only as
    #   "sk-ant-...", so the prefix after sk-ant- is not checked;
    # - :other for anything else: two different credentials, an
    #   Authorization header that is not a Bearer token, a credential header
    #   that came twice, a key of another provider, and a Console Admin API
    #   key (sk-ant-admin..., the prefix that the Admin API keys page
    #   documents), which "can't call Claude" (that page) and manages the
    #   whole organization: forwarding it could only fail, and refusing it
    #   keeps it from leaving the machine. An Enterprise Admin API key starts
    #   with sk-ant-api01- (same page) and cannot be told apart; the provider
    #   refuses it.
    def classify(headers, _args = nil)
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
      return :oauth if SIGN_IN_PREFIXES.any? { |p| credential.start_with?(p) }
      return :other if credential.start_with?('sk-ant-admin')
      return :api_key if credential.start_with?('sk-ant-')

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
