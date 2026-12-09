# The built-in rules (see rules.rb). AGENT_KIT_RULES in kit.env names the
# ones in force; README.md says which are in force by default, and why.

module Kit
  module Rules
    module Builtin
      module_function

      # The words of a shell command, without surrounding quotes.
      def words(segment)
        segment.strip.split(/\s+/).map { |w| w.sub(/\A["']/, '').sub(/["']\z/, '') }
      end

      # The branch that a refspec of git push writes: the part after ":",
      # without "+" and "refs/heads/".
      def destination(refspec)
        dst = refspec.include?(':') ? refspec.split(':', -1).last.to_s : refspec
        dst.sub(/\A\+/, '').sub(%r{\Arefs/heads/}, '')
      end

      # True when a segment of the command runs git push with a refspec
      # whose destination is one of branches.
      def push_to?(command, branches)
        command.split(/;|&&|\|\||\||\n/).any? do |segment|
          w = words(segment)
          g = w.index('git')
          next false unless g

          rest = w[(g + 1)..-1] || []
          p = rest.index('push')
          next false unless p

          args = (rest[(p + 1)..-1] || []).reject { |a| a.start_with?('-') }
          (args[1..-1] || []).any? { |ref| branches.include?(destination(ref)) }
        end
      end

      # The path without "." and "..", or nil for a relative path.
      def normalize(path)
        return nil unless path.start_with?('/')

        out = []
        path.split('/').each do |part|
          next if part.empty? || part == '.'

          part == '..' ? out.pop : out << part
        end
        '/' + out.join('/')
      end

      def under?(path, root)
        return false if root.nil? || root.empty?

        path == root || path.start_with?(root == '/' ? '/' : root + '/')
      end
    end

    define 'no-push-to-main',
           'Stops git push that names main or master as the branch to write (Claude Code, Codex and Antigravity CLI)' do |call|
      next nil unless call.shell?

      if Builtin.push_to?(call.command, %w[main master])
        'git push to main or master is stopped by the rule no-push-to-main of ngx-mruby-agent-kit. ' \
          'Push a topic branch and open a pull request, or ask the user to push.'
      end
    end

    define 'mcp-allow-list',
           'Stops an MCP tool whose server or tool is not in AGENT_KIT_MCP_ALLOW (Claude Code)' do |call|
      next nil unless call.mcp?

      allowed = setting('AGENT_KIT_MCP_ALLOW').split(',').map(&:strip).reject(&:empty?)
      ok = allowed.any? do |a|
        call.tool == "mcp__#{a}" || (!a.include?('__') && call.tool.start_with?("mcp__#{a}__"))
      end
      unless ok
        "The MCP tool #{call.tool} is not in the allow-list of ngx-mruby-agent-kit (AGENT_KIT_MCP_ALLOW), " \
          'so the rule mcp-allow-list stopped it. Ask the user to add it to the list if it is needed.'
      end
    end

    define 'no-write-outside-project',
           'Stops Write, Edit and NotebookEdit of a file outside the working directory and the scratchpad (Claude Code)' do |call|
      next nil if call.antigravity? || !%w[Write Edit MultiEdit NotebookEdit].include?(call.tool)

      path = Builtin.normalize(call.file_path.tr('\\', '/'))
      next nil if path.nil?

      roots = [call.cwd, call.scratchpad].map { |d| Builtin.normalize(d.tr('\\', '/')) }
      unless roots.any? { |root| Builtin.under?(path, root) }
        'The file is outside the working directory of this session, so the rule no-write-outside-project ' \
          'of ngx-mruby-agent-kit stopped the write. Ask the user to make the change.'
      end
    end
  end
end
