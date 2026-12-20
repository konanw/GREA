"""Sign an Android build for delivery, once per distribution channel.

Unity signs with a test key. Here the same build gets its channel mark and the release key, so every channel ships exactly
the code that was checked. The key is read from the environment and appears in no command line, log or file.
"""

import os
import re
import shutil
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from jsonschema import Draft202012Validator

from grea.contracts.release import CHANNEL, PACKAGE, PACKAGE_DOCUMENT
from grea.kernel.errors import fail
from grea.kernel.io import encoded, new_output, write_json
from grea.kernel.output_limits import BUILD_FILE_BYTES, digest_file

from . import mobile
from .android_tools import Tools
from .artifact import read_manifest

# Read by the game as StreamingAssets/grea-channel.json.
MARK = "assets/grea-channel.json"
KEYSTORE, STORE_PASSWORD, ALIAS, KEY_PASSWORD = ("GREA_ANDROID_KEYSTORE", "GREA_ANDROID_KEYSTORE_PASSWORD", "GREA_ANDROID_KEY_ALIAS",
                                                 "GREA_ANDROID_KEY_PASSWORD")
SIGNATURE = re.compile(r"META-INF/(MANIFEST\.MF|.+\.(SF|RSA|DSA|EC))$", re.IGNORECASE)
SHA256_LINE = re.compile(r"SHA-?256(?: digest)?:\s*([0-9A-Fa-f:]{64,95})")
DEFAULT_ID = re.compile(r"^com\.(defaultcompany|company|yourcompany|example)\.", re.IGNORECASE)


def signing_key(test):
    """(mode, keystore, alias, secrets). Missing settings are named; their values never are."""
    if test:
        store = Path(mobile.android_home()["ANDROID_USER_HOME"]) / "debug.keystore"
        if not store.is_file():
            fail("RELEASE_TEST_KEY", store, "这台机器上还没有测试密钥。先用 release-build 构建一次 Android。")
        return "test", store, "androiddebugkey", {STORE_PASSWORD: "android", KEY_PASSWORD: "android"}
    missing = [name for name in (KEYSTORE, STORE_PASSWORD, ALIAS) if not os.environ.get(name)]
    if missing:
        fail("RELEASE_SIGNING_KEY", ", ".join(missing), "没有设置正式签名用的环境变量。只想试装时用 --test-signing。")
    store = Path(os.environ[KEYSTORE]).expanduser()
    if not store.is_file():
        fail("RELEASE_SIGNING_KEY", KEYSTORE, "这个环境变量指向的密钥库文件不存在。")
    password = os.environ[STORE_PASSWORD]
    return "release", store.resolve(), os.environ[ALIAS], {STORE_PASSWORD: password, KEY_PASSWORD: os.environ.get(KEY_PASSWORD) or password}


def mark(package, target, channel, release):
    """Copy the package without its test signature, and add the channel. Every other file keeps its bytes."""
    text = encoded(dict(contract="grea-channel/1", channel=channel, releaseId=release))
    name = ("base/" if package.suffix == ".aab" else "") + MARK
    with zipfile.ZipFile(package) as source, zipfile.ZipFile(target, "w") as result:
        rows = source.infolist()
        if any(row.filename == name for row in rows):
            fail("RELEASE_CHANNEL_RESERVED", name, "工程的 StreamingAssets 里已有这个文件，它留给渠道标识使用。")
        for row in rows:
            if row.is_dir() or SIGNATURE.match(row.filename):
                continue
            entry = zipfile.ZipInfo(row.filename, row.date_time)
            entry.compress_type, entry.external_attr = row.compress_type, row.external_attr
            with source.open(row) as reader, result.open(entry, "w", force_zip64=row.file_size >= 1 << 31) as writer:
                shutil.copyfileobj(reader, writer, 1024**2)
        if channel:
            entry = zipfile.ZipInfo(name, (1981, 1, 1, 1, 1, 2))
            entry.compress_type = zipfile.ZIP_DEFLATED
            result.writestr(entry, text)


def sign(tools, source, target, store, alias, secrets):
    """Align, sign and verify; returns the fingerprint of the certificate that the finished package carries."""
    if target.suffix == ".apk":
        aligned = source.with_suffix(".aligned.apk")
        # 16 KiB pages: Android 15 devices and Google Play need it for uncompressed libraries.
        tools.run(tools.zipalign, "-f", "-P", "16", "4", source, aligned)
        tools.run(tools.java, "-jar", tools.apksigner, "sign", "--ks", store, "--ks-key-alias", alias, "--ks-pass", "env:" + STORE_PASSWORD,
                  "--key-pass", "env:" + KEY_PASSWORD, "--out", target, aligned, secrets=secrets, code="RELEASE_SIGNING")
        aligned.unlink()
        target.with_name(target.name + ".idsig").unlink(missing_ok=True)
        tools.run(tools.zipalign, "-c", "-P", "16", "4", target)
        text = tools.run(tools.java, "-jar", tools.apksigner, "verify", "--print-certs", target, code="RELEASE_SIGNING")
    else:
        tools.run(tools.jarsigner, "-keystore", store, "-storepass:env", STORE_PASSWORD, "-keypass:env", KEY_PASSWORD, "-signedjar", target,
                  source, alias, secrets=secrets, code="RELEASE_SIGNING")
        tools.run(tools.jarsigner, "-verify", target, code="RELEASE_SIGNING")
        text = tools.run(tools.keytool, "-printcert", "-jarfile", target, code="RELEASE_SIGNING")
    found = SHA256_LINE.search(text)
    if not found:
        fail("RELEASE_SIGNING", target, "签名后读不出证书指纹。")
    return found.group(1).replace(":", "").lower()


def package(build, output, editor, *, channels=(), test=False, progress=lambda text: None):
    manifest, root = read_manifest(build, ("android",))
    parameters, app = manifest["parameters"], manifest["app"]
    for channel in channels:
        if not re.fullmatch(CHANNEL, channel):
            fail("RELEASE_CHANNEL", channel, "渠道标识用 1 到 32 个小写字母、数字、减号或下划线，以字母或数字开头。")
    if len(set(channels)) != len(channels):
        fail("RELEASE_CHANNEL", ", ".join(channels), "渠道标识重复。")
    if not test:
        if parameters["development"]:
            fail("RELEASE_DEVELOPMENT_BUILD", manifest["releaseId"], "这是开发构建，不能用正式密钥签名。请去掉 --development 重新构建。")
        if DEFAULT_ID.match(app["id"]):
            fail("RELEASE_APPLICATION_ID", app["id"], "包名还是 Unity 的默认值，发布后不能再改。请在 Release/release.json 写 applicationId。")
    tools = Tools(editor)
    mode, store, alias, secrets = signing_key(test)
    warnings = []
    if manifest["source"]["commit"] is None:
        warnings.append("工程不在 Git 仓库里，这次发布对不上提交。")
    elif manifest["source"]["dirty"]:
        warnings.append("构建时有未提交的改动，这次发布对不上提交。")
    output = new_output(output, [Path(build)])
    source = root / f"{mobile.NAME}.{parameters['package']}"
    rows, certificates = [], set()
    try:
        with tempfile.TemporaryDirectory(dir=output, prefix=".work-") as work:
            for channel in channels or (None,):
                progress(f"签名：{channel or '不带渠道标识'}")
                name = "-".join(filter(None, (app["id"], app["version"], app["buildNumber"], channel)))
                target, copy = output / (re.sub(r"[^A-Za-z0-9._-]", "_", name) + source.suffix), Path(work) / ("package" + source.suffix)
                mark(source, copy, channel, manifest["releaseId"])
                certificates.add(sign(tools, copy, target, store, alias, secrets))
                rows.append(dict(channel=channel, path=target.name, bytes=target.stat().st_size,
                                 sha256=digest_file(target, max_bytes=BUILD_FILE_BYTES)))
    except BaseException:
        shutil.rmtree(output, ignore_errors=True)  # Some channels without the others are no delivery.
        raise
    [certificate] = certificates
    result = dict(contract=PACKAGE, createdUtc=datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
                  releaseId=manifest["releaseId"], contentSha256=manifest["artifact"]["contentSha256"], commit=manifest["source"]["commit"],
                  app=app, format=parameters["package"], signing=dict(mode=mode, certificateSha256=certificate), packages=rows, warnings=warnings)
    Draft202012Validator(PACKAGE_DOCUMENT).validate(result)
    write_json(output / "release-package.json", result)
    return dict(result, report=str(output / "release-package.json"))
