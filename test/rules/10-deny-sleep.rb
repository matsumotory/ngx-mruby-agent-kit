# A rule of the user's rules directory, for test/companion_test.py: it is
# in force without being named in AGENT_KIT_RULES.
Kit::Rules.define 'test-no-long-sleep', 'Stops sleep of more than 60 seconds' do |call|
  m = call.tool == 'Bash' ? call.command.match(/\Asleep\s+([0-9]+)/) : nil
  'sleep of more than a minute is stopped by a test rule' if m && m[1].to_i > 60
end

# A rule that raises: the call goes on.
Kit::Rules.define 'test-raises', 'Raises on the tool RaiseTest' do |call|
  raise 'a rule that fails' if call.tool == 'RaiseTest'
end
