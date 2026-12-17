"""The plugin has one distribution. Hosts remain separate acceptance environments."""
ARCHIVE = 'grea-plugin.zip'
TARGETS = ('portable',)


def native_target():
    return 'portable'


def client_launch(client):
    script = './launch.py' if client=='codex' else '${CLAUDE_PLUGIN_ROOT}/launch.py'
    value = {'command':'uv','args':['run','--no-project','--python','3.12','--','python','-I','-B',script,'mcp']}
    if client=='codex':
        value['cwd']='.'
        value['env_vars']=['GREA_TOOLS_HOME','GREA_PROVIDERS','GREA_RUNTIME_SOURCE','GREA_OFFLINE','UV_OFFLINE','UV_CACHE_DIR','UV_PYTHON_INSTALL_DIR']
        value['startup_timeout_sec']=180
        # Codex cancels a tool call after 300 seconds by default; run_tool accepts budgets up to 3600 seconds.
        value['tool_timeout_sec']=3700
    else:
        value['type']='stdio'
    return value


def archive_name(target):
    if target not in TARGETS:
        raise ValueError('Unknown plugin format')
    return ARCHIVE


def report_name(target):
    if target not in TARGETS:
        raise ValueError('Unknown plugin format')
    return 'plugin-acceptance.json'
