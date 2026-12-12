"""Command declarations for the standalone ARM64 recovery pipeline."""

from grea.contracts.command import StageActions

actions = StageActions("recovery")


@actions.declare("extract-android-il2cpp")
def _extract_parameters(sub):
    from grea.recovery.code.arm64.android_inputs import ABIS

    parser = sub.add_parser("extract-android-il2cpp", help="Pin an Android package and extract its IL2CPP payloads")
    parser.add_argument("--package", required=True, help="APK, AAB or XAPK archive")
    parser.add_argument("--expected-package", required=True, help="SHA-256 of the complete package")
    parser.add_argument("--abi", choices=ABIS, default="arm64-v8a")
    parser.add_argument("--out", required=True, help="New directory for the payloads and android.json")


@actions.handle("extract-android-il2cpp")
def _extract(args, *, usage_parser):
    from grea.recovery.code.arm64.android_inputs import extract

    return extract(args.package, args.expected_package, args.abi, args.out), 0


@actions.declare("normalize-il2cpp-metadata")
def _normalize_parameters(sub):
    parser = sub.add_parser("normalize-il2cpp-metadata", help="Validate standard v29 or normalize a declared v29 envelope")
    parser.add_argument("--metadata", required=True)
    parser.add_argument("--expected-metadata", required=True)
    parser.add_argument("--recipe", help="JSON recipe for a nonstandard v29 envelope")
    parser.add_argument("--expected-recipe")
    parser.add_argument("--binary", help="ELF bytes containing the recipe's name and literal byte parameters")
    parser.add_argument("--expected-binary")
    parser.add_argument("--out", required=True, help="New directory for metadata-v29.dat and metadata.json")


@actions.handle("normalize-il2cpp-metadata")
def _normalize(args, *, usage_parser):
    from grea.recovery.code.arm64.android_inputs import normalize

    return normalize(args.metadata, args.expected_metadata, args.out, recipe=args.recipe,
                     expected_recipe=args.expected_recipe, binary=args.binary, expected_binary=args.expected_binary), 0


@actions.declare("locate-arm64-registrations")
def _locate_parameters(sub):
    parser = sub.add_parser("locate-arm64-registrations", help="Find ARM64 IL2CPP tables and generate a pinned recovery request")
    parser.add_argument("--binary", required=True)
    parser.add_argument("--expected-binary", required=True)
    parser.add_argument("--metadata", required=True, help="Normalized v29 metadata")
    parser.add_argument("--expected-metadata", required=True)
    parser.add_argument("--provider", action="append", choices=("il2cppdumper", "cpp2il"), default=[],
                        help="Optional locked IL2CPP cross-check provider (repeatable)")
    parser.add_argument("--unity-version", help="Unity editor version required for Cpp2IL")
    parser.add_argument("--out", required=True, help="New directory for request.json and registration.json")


@actions.handle("locate-arm64-registrations")
def _locate(args, *, usage_parser):
    from grea.recovery.code.arm64.android_registration import locate

    result = locate(args.binary, args.expected_binary, args.metadata, args.expected_metadata, args.out,
                    providers=args.provider, unity_version=args.unity_version)
    return result, int(result["status"] != "located")


@actions.declare("publish-arm64-methods")
def _publish_parameters(sub):
    parser = sub.add_parser("publish-arm64-methods", help="Verify and bundle an ARM64 recovery run by assembly")
    parser.add_argument("--run", required=True, help="Directory from recover-arm64-methods")
    parser.add_argument("--compare", help="Independently generated recovery directory for bytewise comparison")
    parser.add_argument("--out", required=True, help="New publication directory")


@actions.handle("publish-arm64-methods")
def _publish(args, *, usage_parser):
    from grea.recovery.code.arm64.publication import publish

    result = publish(args.run, args.out, compare=args.compare)
    return result, int(result["status"] != "published")


@actions.declare("verify-arm64-methods")
def _verify_parameters(sub):
    parser = sub.add_parser("verify-arm64-methods", help="Compare ELF instruction execution and compiled C# bit traces")
    parser.add_argument("--manifest", required=True, help="Same request.json used for recover-arm64-methods")
    parser.add_argument("--expected-manifest", required=True)
    parser.add_argument("--run", required=True, help="Directory from recover-arm64-methods")
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument("--suite", help="JSON suite of MethodDef calls, object fields and exact scalar bits")
    selection.add_argument("--assembly", action="append", help="Deterministic one-call scalar vectors for an assembly (repeatable)")
    parser.add_argument("--boundary", action="store_true",
                        help="Compare open call-boundary arguments, scripted effects and caller results")
    parser.add_argument("--expected-suite", help="SHA-256 of an explicit suite")
    parser.add_argument("--out", required=True, help="New directory for executable traces and behavior.json")


@actions.handle("verify-arm64-methods")
def _verify(args, *, usage_parser):
    from grea.recovery.code.arm64.behavior import verify

    result = verify(args.manifest, args.expected_manifest, args.run, args.out, suite=args.suite,
                    expected_suite=args.expected_suite, assemblies=args.assembly, boundary=args.boundary)
    summary = {key: result[key] for key in ("status", "cases", "methods", "byAssembly")}
    return dict(summary, report="behavior.json"), int(result["status"] != "matched")
