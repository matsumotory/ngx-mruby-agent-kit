# Rules for test/companion_test.py that need a part of the hook's input which
# the kit may not be able to read: they cannot judge the call then. The first
# reads a field of the tool's input that the kit does not know by name.
Kit::Rules.define 'test-input-field', 'Stops the tool InputTest when its note says stop' do |call|
  'the note says stop' if call.tool == 'InputTest' && call.input['note'] == 'stop'
end

Kit::Rules.define 'test-cwd', 'Stops the tool CwdTest in the directory /work/stop' do |call|
  'this directory is stopped' if call.tool == 'CwdTest' && call.cwd == '/work/stop'
end
