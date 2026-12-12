"""Place generated global C# helpers in the product namespace before the candidate is sealed."""
import re


_NAMESPACE = re.compile(rb'^\s*namespace\s+[A-Za-z_]', re.MULTILINE)
_HEADER = re.compile(rb'\A(?:\xef\xbb\xbf)?(?:(?:[ \t]*//[^\r\n]*|[ \t]*#(?:define|undef)[^\r\n]*|[ \t]*)\r?\n)*')


def generated_source(body, namespace):
    """Scope partial Editor helpers to the same type as the importer in the candidate."""
    if namespace != 'Grea' or _NAMESPACE.search(body):
        return body
    prefix = _HEADER.match(body).end()
    return body[:prefix] + b'namespace Grea\n{\n' + body[prefix:] + b'\n}\n'


def apply_generated_root(project):
    from grea.recovery.pipeline.business_scripts import finish_templates
    finish_templates(project)
    from grea.recovery.targets.unity import generated_meta, guid
    # This tree is owned by the converter. Vendor packages and imported user code keep their identity.
    for script in sorted((project / 'Assets/Game').rglob('*.cs')):
        body = script.read_bytes()
        scoped = generated_source(body, 'Grea')
        if scoped != body:
            script.write_bytes(scoped)
        generated_meta(script, 'generated-script', script.relative_to(project).as_posix())
    for root in (project/'Assets/Game', project/'Assets/StreamingAssets', project/'Assets/Plugins'):
        if root.is_dir():
            for asset in (root, *sorted(root.rglob('*'))):
                if asset.suffix == '.meta' or asset.name.startswith('.'):
                    continue
                identity = asset.relative_to(project).as_posix()
                if asset.is_dir():
                    meta = asset.with_name(asset.name + '.meta')
                    if not meta.exists():
                        meta.write_text('fileFormatVersion: 2\nguid: '+guid('generated-directory', identity)
                                        +'\nfolderAsset: yes\nDefaultImporter:\n  externalObjects: {}\n', encoding='utf-8', newline='\n')
                else:
                    generated_meta(asset, 'generated-path', identity)
