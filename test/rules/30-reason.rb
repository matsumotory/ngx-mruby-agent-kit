# A rule whose reason holds every kind of character that JSON escapes, for
# test/companion_test.py: bin/agent-kit-hook passes on the answer as the
# proxy writes it.
Kit::Rules.define 'test-reason', 'Stops the command reason-test with a reason of special characters' do |call|
  "a \"quoted\" word, a \\ backslash, a / slash,\na line break, a tab\t, \x1b, \x7f and 日本語" if call.command == 'reason-test'
end
