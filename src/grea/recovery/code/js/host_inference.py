"""Source-pinned host inference feeding the existing typed code emitter."""
import argparse


def run(args):
    from grea.recovery.code.js.code_host_inference import run as infer_hosts
    from grea.kernel.errors import fail
    try:
        return infer_hosts(args.source, args.manifest, args.output)
    except (ValueError, KeyError, TypeError) as error:
        fail('CODE_HOST_INFERENCE_INPUT', '$', str(error))
