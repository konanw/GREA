"""Public declaration closure for an exported candidate corpus."""
import argparse


def command():
    import subprocess
    from grea.contracts.command import Command, structured
    from grea.development.result import development_result
    from grea.development.csharp import build_roslyn_tool
    from grea.kernel.errors import fail
    from grea.recovery.code.wasm.corpus_closure import close, TOOL
    parser = argparse.ArgumentParser()
    for key in ('manifest', 'expected-manifest', 'output'):
        parser.add_argument('--' + key, required=True)
    parser.add_argument('--timeout-seconds', type=int, default=3600)

    def run(args):
        if not 60 <= args.timeout_seconds <= 6 * 3600:
            fail('CORPUS_CLOSURE_BUDGET', str(args.timeout_seconds), 'Explicit 60..21600 second tool budget')

        def run_tool(source, request):
            temp, dll, identity = build_roslyn_tool(source, TOOL)
            try:
                done = subprocess.run([identity['dotnet'], str(dll), str(request)], capture_output=True, text=True,
                                      timeout=args.timeout_seconds)
            except subprocess.TimeoutExpired:
                fail('CORPUS_CLOSURE_TIMEOUT', str(request), 'Closure tool exceeded its explicit budget')
            finally:
                temp.cleanup()
            if done.returncode != 0:
                fail('CORPUS_CLOSURE_TOOL_FAILED', str(request), (done.stderr or done.stdout)[-2000:])
            return {k: identity[k] for k in ('sdkVersion', 'hashes', 'helperSha256', 'helperBinarySha256', 'helperBuild')}

        result = close(args, run_tool=run_tool)
        # Remaining compiler errors are a reported, incomplete closure rather than a failed run.
        return dict(result, status='ok' if result['status'] == 'closed' else 'partial')

    return Command('code', 'close-candidate-corpus', (), parser, dict(command='code', action='close-candidate-corpus'),
                   'Compile a pinned candidate corpus per source assembly and render the types it references but does not '
                   'declare as declaration-only C# from pinned declaration assemblies; reports remaining errors, never adopts.',
                   structured(lambda args: development_result(args, operation=run)))
