# The built-in rules (see rules.rb). AGENT_KIT_RULES in kit.env names the
# ones in force; README.md says which are in force by default, and why.

module Kit
  module Rules
    module Builtin
      module_function

      # What stands between two commands: the operators, the brackets of a
      # subshell or a substitution, and the line break. The "&" of a
      # redirection (2>&1, &>) is not one.
      BETWEEN = /[;|()\n]|(?<![<>])&(?!>)/
      BETWEEN_SH = /[;|()\n`]|(?<![<>])&(?!>)/

      # The commands of a command line. A line that ends with a backslash goes
      # on in the next one, in PowerShell one that ends with a backquote. The
      # name of the tool does not always say which shell runs the line, so a
      # line with a backquote is read in both ways.
      def commands(line)
        list = line.gsub(/\\\r?\n/, '').split(BETWEEN_SH)
        line.include?('`') ? list + line.gsub(/`\r?\n/, ' ').gsub('`', '').split(BETWEEN) : list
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

      # True when a command of the line runs git push with a refspec whose
      # destination is one of branches. It reads the text only: not the value
      # of a variable, an alias, a script, or the branch that git would choose.
      # A line of more commands than an Array can hold raises ArgumentError.
      def push_to?(line, branches)
        return false unless line.include?('push')

        commands(line).any? do |command|
          next false unless command.include?('push')

          w = words(command)
          g = nil
          w.each_with_index { |x, i| g ||= i if git?(x) }
          next false unless g

          rest = w[(g + 1)..-1] || []
          p = rest.index('push')
          next false unless p

          args = (rest[(p + 1)..-1] || []).reject { |a| a.start_with?('-') }
          (args[1..-1] || []).any? { |ref| branches.include?(destination(ref)) }
        end
      end

      # True when the list allows the MCP tool <server>__<tool>: an entry
      # server__tool allows that tool, and an entry server every tool of the
      # server. server is the name that the agent gave, or "": Claude Code
      # writes "_" in a tool's name for each character of the server's name
      # that is not a letter, a digit, "_" or "-" (its MCP page). Without
      # that name, docs__x__y may be the tool x__y of docs or the tool y of
      # docs__x, so only an entry of its own allows it.
      def mcp_allowed?(tool, server, list)
        return true if list.include?(tool)

        servers = list.reject { |entry| entry.include?('__') }
        if server.empty?
          parts = tool.split('__', -1)
          parts.length == 2 && servers.include?(parts[0])
        else
          name = server.gsub(/[^A-Za-z0-9_-]/, '_')
          servers.include?(name) && tool.start_with?("#{name}__")
        end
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
