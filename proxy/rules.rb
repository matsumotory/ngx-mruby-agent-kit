# The rules for tool calls, written in Ruby (nginx.conf runs this file
# once, after kit.rb). Claude Code, Codex and Antigravity CLI ask the kit
# before each tool call (a PreToolUse hook, hooks.rb); each rule in force
# looks at the call and either stops it, with a reason that the agent
# reads, or lets it go on.
#
# A rule only stops a call. It never allows one: the agent's own
# permission settings and prompts stay in force, and the rules add to them.
#
# A rule is defined with Kit::Rules.define:
#
#   Kit::Rules.define 'no-rm-rf', 'Stops rm -rf of the root directory' do |call|
#     'rm -rf / is not allowed here' if call.tool == 'Bash' && call.command =~ /rm\s+-rf\s+\/(\s|\z)/
#   end
#
# The block gets a Kit::Rules::Call and returns a reason (a String) to stop
# the call, or nil to let it go on. The built-in rules are in
# rules/builtin.rb and are in force when AGENT_KIT_RULES names them; the
# rules of the files in the user's rules directory are always in force.
# A rule that raises lets the call go on; nginx's error log names it.
module Kit
  module Rules
    Rule = Struct.new(:name, :summary, :source, :block)
    # The longest reason that the kit returns and shows.
    REASON_MAX = 300
    # The built-in rules in force when AGENT_KIT_RULES is not set.
    DEFAULT_BUILTIN = %w[no-push-to-main].freeze

    # The tool of Antigravity CLI that runs a shell command, and the field
    # of its arguments that holds the command (the CLI's hooks page shows
    # run_command with CommandLine).
    ANTIGRAVITY_SHELL = 'run_command'
    ANTIGRAVITY_COMMAND = 'CommandLine'
    # The tools of Claude Code that run a shell command in the field command
    # (Bash is Codex's name as well). Monitor also watches a WebSocket, then
    # without a command.
    SHELL_TOOLS = %w[Bash PowerShell Monitor].freeze

    # One tool call, as the PreToolUse hook gives it. The input is read in
    # memory only; the kit never stores or logs it. agent is "claude-code",
    # "codex" or "antigravity". Codex names its shell tool Bash, with the
    # command in tool_input.command, as Claude Code does
    # (codex-rs/hooks/src/events/pre_tool_use.rs of openai/codex); Antigravity
    # CLI names its tools differently.
    #
    # unread names what the kit could not read (hooks.rb): cwd, scratchpad or
    # mcp_server; input, when it could not read the whole input of the tool,
    # which then holds only fields of FIELDS; and the fields of FIELDS that it
    # could not read either. missed? says whether a rule looked at one of
    # them: it saw nothing there, and could not judge the call by it.
    class Call
      # The fields of the input that the methods below read.
      FIELDS = ['command', 'file_path', 'notebook_path', ANTIGRAVITY_COMMAND].freeze

      attr_reader :tool, :session, :agent

      def initialize(tool, input, cwd, session, scratchpad, mcp_server, agent = 'claude-code', unread = [])
        @tool = tool.to_s
        @input = input.is_a?(Hash) ? input : {}
        @cwd = cwd.to_s
        @session = session.to_s
        @scratchpad = scratchpad.to_s
        @mcp_server = mcp_server.to_s
        @agent = agent.to_s
        @unread = unread
        @missed = false
      end

      def input
        look('input', @input)
      end

      def cwd
        look('cwd', @cwd)
      end

      def scratchpad
        look('scratchpad', @scratchpad)
      end

      def mcp_server
        look('mcp_server', @mcp_server)
      end

      def missed?
        @missed
      end

      # value, after noting whether the kit could not read name.
      def look(name, value)
        @missed = true if @unread.include?(name)
        value
      end

      def antigravity?
        @agent == 'antigravity'
      end

      # True for a call that runs a shell command: Bash, PowerShell or
      # Monitor of Claude Code (Bash of Codex), run_command of Antigravity
      # CLI.
      def shell?
        antigravity? ? @tool == ANTIGRAVITY_SHELL : SHELL_TOOLS.include?(@tool)
      end

      # The command of a shell call (see shell?), or "".
      def command
        field(antigravity? ? ANTIGRAVITY_COMMAND : 'command').to_s
      end

      # The file that a Write, Edit, Read or NotebookEdit call names, or "".
      def file_path
        (field('file_path') || field('notebook_path')).to_s
      end

      # One of FIELDS, or nil.
      def field(name)
        look(name, @input[name])
      end

      # True for an MCP tool of Claude Code or Codex (mcp__<server>__<tool>,
      # on the hooks pages of both). The kit does not know how Antigravity
      # CLI names an MCP tool in its hook input, so it is false there.
      def mcp?
        !antigravity? && @tool.start_with?('mcp__')
      end
    end

    @rules = []
    @source = 'builtin'
    @load_errors = []
    @enabled = []
    @settings = {}

    module_function

    def load_errors
      @load_errors
    end

    def define(name, summary = '', &block)
      raise ArgumentError, 'a rule needs a block' unless block
      raise ArgumentError, "a rule named #{name} is defined already" if @rules.any? { |r| r.name == name.to_s }

      @rules << Rule.new(name.to_s, summary.to_s, @source, block)
    end

    # The rule files (*.rb) of a directory, in the order of their names.
    def files(dir)
      Dir.entries(dir).select { |f| f.end_with?('.rb') && !f.start_with?('.') }.sort.map { |f| dir + '/' + f }
    rescue StandardError
      []
    end

    # Runs the block, which loads one rule file, with the rules that it
    # defines marked as coming from source. A file that fails to load
    # defines no rule, and its error is shown on the dashboard. (nginx.conf
    # evaluates the file itself, at the top level of mruby_init_code: code
    # evaluated inside a method of this module does not see its methods.)
    def loading(source, label)
      @source = source
      before = @rules.length
      begin
        yield
      rescue Exception => e # a syntax error of a user's file is a ScriptError
        @rules = @rules[0, before]
        @load_errors << "#{label}: #{e.class}: #{e.message.to_s[0, 200]}"
      end
    ensure
      @source = 'builtin'
    end

    # The rules in force: the built-in rules that AGENT_KIT_RULES names
    # (DEFAULT_BUILTIN when it is not set, none when it is "none"), and
    # every rule of the user's files.
    def configure(env)
      @settings = {}
      %w[AGENT_KIT_MCP_ALLOW].each { |k| @settings[k] = env[k].to_s }
      names = env['AGENT_KIT_RULES']
      names = names.nil? ? DEFAULT_BUILTIN : names.to_s.split(',').map(&:strip).reject(&:empty?)
      names = [] if names == ['none']
      unknown = names.reject { |n| @rules.any? { |r| r.source == 'builtin' && r.name == n } }
      unknown.each { |n| @load_errors << "AGENT_KIT_RULES: no built-in rule is named #{n}" }
      @enabled = @rules.select { |r| r.source != 'builtin' || names.include?(r.name) }
    end

    # A setting of kit.env that the rules may read (nginx passes only the
    # variables that nginx.conf names).
    def setting(name)
      @settings[name].to_s
    end

    # [rule, reason] of the first rule in force that stops the call, or nil.
    def evaluate(call)
      @enabled.each do |rule|
        reason = begin
          rule.block.call(call)
        rescue StandardError => e
          Nginx.errlogger Nginx::LOG_ERR, "agent kit: rule #{rule.name} raised #{e.class}; the call goes on"
          nil
        end
        next unless reason.is_a?(String) && !reason.empty?

        return [rule, reason.length > REASON_MAX ? reason[0, REASON_MAX] : reason]
      end
      nil
    end

    def listing
      @rules.map do |r|
        { 'name' => r.name, 'summary' => r.summary, 'source' => r.source, 'in_force' => @enabled.include?(r) }
      end
    end
  end
end
