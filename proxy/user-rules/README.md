# User rules

`bin/agent-kit-start` mounts the directory `rules` of the kit's state
directory in place of this one, so this directory is used only when the
proxy is started some other way. Each `*.rb` file there defines rules with
`Kit::Rules.define`; README.md of the repository has the format.
