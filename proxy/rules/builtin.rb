# The built-in rules (see rules.rb). AGENT_KIT_RULES in kit.env names the
# ones in force; README.md says which are in force by default, and why.

module Kit
  module Rules
    module Builtin
      module_function

      # What stands between two commands: the operators, the brackets of a
      # subshell or a substitution, and the line break. The "&" of a
      # redirection (2>&1, &>) is not one.
      BETWEEN = /[;|()\n`]|(?<![<>])&(?!>)/
      # A quoted string, and a pair of brackets or backquotes that holds no
      # other pair, each on one line.
      QUOTED = /"[^"\n]*"|'[^'\n]*'/
      ENCLOSED = /\([^()\n]*\)|`[^`\n]*`/
      # How deep such pairs in pairs are read, and how many quotes and
      # brackets the lines of a command may have: a hook waits for 3 seconds.
      DEPTH = 4
      PAIRS_MAX = 10_000

      # The text with each part that pattern finds as a part of one word: "_"
      # stands for each character that would end the word or the command.
      def in_one_word(text, pattern)
        text.gsub(pattern) { |part| part.gsub(/[\s;|&<>()`]/, '_') }
      end

      # The lines of a command that may push to one of branches: those that
      # have the word push and the name of a branch, which may have quotes or a
      # backslash in it. A line that ends with a backslash goes on in the next
      # one, in PowerShell one that ends with a backquote. The name of the tool
      # does not always say which shell runs the command, so one with a
      # backquote is read in both ways.
      def push_lines(command, branches)
        texts = [command.gsub(/\\\r?\n/, '')]
        texts << command.gsub(/`\r?\n/, ' ').gsub('`', '') if command.include?('`')
        texts.map { |text| text.split("\n") }.flatten.select do |line|
          next false unless line.include?('push')

          plain = line.delete('"\'\\\\')
          branches.any? { |name| plain.include?(name) }
        end
      end

      # The ways to read a line. What quotes, brackets and backquotes hold may
      # be a command of its own (a subshell, a substitution, the command after
      # bash -c), or a part of a word of the command around it, like the source
      # of git push origin $(git rev-parse HEAD):main. So the line is read as
      # it is, then with each pair as a part of a word, the inner ones first,
      # and both again with the quoted strings as parts of words.
      def readings(line)
        [line, in_one_word(line, QUOTED)].uniq.map do |text|
          levels = [text]
          DEPTH.times do
            outer = in_one_word(levels.last, ENCLOSED)
            break if outer == levels.last

            levels << outer
          end
          levels
        end.flatten
      end

      # The words of a command, without quotes, redirections and the braces
      # of a block.
      def words(command)
        out = []
        file = false # the next word is the file of a redirection such as ">"
        command.split(/\s+/).each do |w|
          if file
            file = false
          elsif w !~ /[<>&"'{}]/
            out << w unless w.empty?
          else
            file = true if w =~ /[<>]&?\z/
            next if w =~ /\A[0-9]*[<>&]/

            w = w.sub(/[<>&].*\z/, '').gsub(/["']/, '').sub(/\A\{+/, '')
            w = w.sub(/\}+\z/, '') unless w.include?('{')
            out << w unless w.empty?
          end
        end
        out
      end

      # True for git, also with its path, as \git and as git.exe.
      def git?(word)
        name = word.split(%r{[/\\]}).last.to_s.downcase
        name == 'git' || name == 'git.exe'
      end

      # The branch that a refspec of git push writes: the part after ":",
      # without "+" and "refs/heads/" or "heads/".
      def destination(refspec)
        dst = refspec.include?(':') ? refspec.split(':', -1).last.to_s : refspec
        dst.gsub('\\', '').sub(/\A\+/, '').sub(%r{\A(refs/)?heads/}, '')
      end

      # True when a command of the text runs git push with a refspec whose
      # destination is one of branches. It reads the text only: not the value
      # of a variable, an alias, a script, or the branch that git would choose.
      # A text of more lines, commands or words than an Array can hold, or of
      # more quotes and brackets than PAIRS_MAX, raises ArgumentError.
      def push_to?(text, branches)
        return false unless text.include?('push')

        lines = push_lines(text, branches)
        raise ArgumentError, 'too many quotes and brackets' if lines.map { |l| l.count('"\'(`') }.inject(0, :+) > PAIRS_MAX

        lines.any? { |line| readings(line).any? { |t| t.split(BETWEEN).any? { |c| pushes_to?(c, branches) } } }
      end

      # The same for one command without operators and brackets.
      def pushes_to?(command, branches)
        return false unless command.include?('push')

        w = words(command)
        g = nil
        w.each_with_index { |x, i| g ||= i if git?(x) }
        return false unless g

        rest = w[(g + 1)..-1] || []
        p = rest.index('push')
        return false unless p

        args = (rest[(p + 1)..-1] || []).reject { |a| a.start_with?('-') }
        (args[1..-1] || []).any? { |ref| branches.include?(destination(ref)) }
      end

      # True when the list allows the MCP tool <server>__<tool>: an entry
      # server__tool allows that tool, and an entry server every tool of the
      # server. server is the name that the agent gave, or "". Without that
      # name, docs__x__y may be the tool x__y of docs or the tool y of
      # docs__x, so only an entry of its own allows it.
      def mcp_allowed?(tool, server, list)
        return true if list.include?(tool)

        servers = list.reject { |entry| entry.include?('__') }
        if server.empty?
          parts = tool.split('__', -1)
          parts.length == 2 && servers.include?(parts[0])
        else
          names = server_names(server)
          names.any? { |n| servers.include?(n) } && names.any? { |n| tool.start_with?("#{n}__") }
        end
      end

      # The name of a server as the names of its tools have it: "_" for each
      # character that is not a letter, a digit, "_" or "-" (Claude Code's MCP
      # page), and the same with one "_" for several together and none at the
      # ends. The second form is the one that the list can hold, since an entry
      # with "__" names a tool; the tools of a server may come with either.
      def server_names(server)
        name = server.gsub(/[^A-Za-z0-9_-]/, '_')
        [name, name.gsub(/_+/, '_').sub(/\A_/, '').sub(/_\z/, '')]
      end

      # The start of an absolute path of Windows: a drive, or a network share.
      WINDOWS_PATH = %r{\A([A-Za-z]:[/\\]|\\\\)}

      # Where path is, by its text: without "." and "..", and for a path of
      # Windows with "/" and in lower case. A relative path starts at cwd. nil
      # for a path that the text does not place: none, one from the home
      # directory, or one relative to a drive (C:a.rb). Symbolic links are
      # not followed: the kit runs in a container and does not see the files.
      def place(path, cwd = '')
        if path =~ WINDOWS_PATH
          path = path.tr('\\', '/').downcase
          start = path.start_with?('//') ? '//' : path[0, 3]
        elsif path.start_with?('/')
          start = '/'
        else
          return nil if path.empty? || cwd.empty? || path =~ /\A(~|[A-Za-z]:)/

          return place("#{cwd}/#{path}")
        end
        out = []
        path[start.length..-1].split('/').each do |part|
          next if part.empty? || part == '.'

          part == '..' ? out.pop : out << part
        end
        start + out.join('/')
      end

      # The same for a directory that a path is compared with. For a path of a
      # drive, a directory that Git Bash writes as /c/work is c:/work.
      def root_for(path, dir)
        root = place(dir)
        return root unless root && path =~ /\A[a-z]:/ && root =~ %r{\A/[A-Za-z](/|\z)}

        "#{root[1].downcase}:/#{root[3..-1].to_s.downcase}"
      end

      def under?(path, root)
        return false if root.nil? || root.empty?

        path == root || path.start_with?(root.end_with?('/') ? root : "#{root}/")
      end
    end

    define 'no-push-to-main',
           'Stops git push that names main or master as the branch to write (Claude Code, Codex and Antigravity CLI)' do |call|
      next nil unless call.shell?

      begin
        if Builtin.push_to?(call.command, %w[main master])
          'git push to main or master is stopped by the rule no-push-to-main of ngx-mruby-agent-kit. ' \
            'Push a topic branch and open a pull request, or ask the user to push.'
        end
      rescue ArgumentError
        'The command is too long for the rule no-push-to-main of ngx-mruby-agent-kit to read, and has the word push. ' \
          'Run it in parts, or from a file.'
      end
    end

    define 'mcp-allow-list',
           'Stops an MCP tool whose server or tool is not in AGENT_KIT_MCP_ALLOW (Claude Code and Codex)' do |call|
      next nil unless call.mcp?

      allowed = setting('AGENT_KIT_MCP_ALLOW').split(',').map(&:strip).reject(&:empty?)
      tool = call.tool.sub(/\Amcp__/, '')
      unless Builtin.mcp_allowed?(tool, call.mcp_server, allowed)
        "The MCP tool #{call.tool} is not in the allow-list of ngx-mruby-agent-kit, so the rule mcp-allow-list " \
          "stopped it. If it is needed, ask the user to add #{tool} or its server to AGENT_KIT_MCP_ALLOW."
      end
    end

    define 'no-write-outside-project',
           'Stops Write, Edit and NotebookEdit of a file outside the working directory and the scratchpad, by the text ' \
           'of its path: symbolic links are not followed (Claude Code)' do |call|
      next nil if call.antigravity? || !%w[Write Edit MultiEdit NotebookEdit].include?(call.tool)

      path = Builtin.place(call.file_path, call.cwd)
      if path.nil?
        next 'The path of the file does not say where it is, so the rule no-write-outside-project of ' \
             'ngx-mruby-agent-kit stopped the write. Name the file with its whole path.'
      end
      unless [call.cwd, call.scratchpad].any? { |dir| Builtin.under?(path, Builtin.root_for(path, dir)) }
        'The file is outside the working directory of this session, so the rule no-write-outside-project ' \
          'of ngx-mruby-agent-kit stopped the write. Ask the user to make the change.'
      end
    end
  end
end
