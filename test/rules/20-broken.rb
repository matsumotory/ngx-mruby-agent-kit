# A rule file with a syntax error, for test/companion_test.py: the proxy
# starts, skips the file, and shows the error on the dashboard.
Kit::Rules.define 'test-broken', 'never loaded' do |call|
  if call.tool == 'Bash'
end
