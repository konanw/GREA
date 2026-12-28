"""Passwords, internal certificates and Redis accounts of one server deployment.

Shared by the development stack (prepare_local.py) and the release package (ops.py). Standard library and openssl only;
runs on Python 3.8 or later.
"""
import hashlib
import secrets
import shutil
import subprocess

CURVE = ("-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes")


def openssl(*args):
    subprocess.run(["openssl", *map(str, args)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def issue_cert(directory, ca, ca_key, name, days):
    request, extensions = directory / "request.pem", directory / "extensions.cnf"
    extensions.write_text(
        "basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\n"
        "subjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid:always\n"
        f"subjectAltName=DNS:{name}\nextendedKeyUsage=serverAuth\n", encoding="utf-8")
    openssl("req", "-new", *CURVE, "-subj", f"/CN={name}", "-keyout", directory / "key.pem", "-out", request)
    openssl("x509", "-req", "-in", request, "-CA", ca, "-CAkey", ca_key, "-CAcreateserial",
            "-days", days, "-extfile", extensions, "-out", directory / "cert.pem")
    request.unlink()
    extensions.unlink()
    shutil.copyfile(str(ca), str(directory / "ca.pem"))


def create(private, game, databases, mysql="mysql", redis="redis", days=90):
    """Fill the empty directory private. databases maps each data owner to its database, which is also its account;
    mysql and redis are the host names the server uses. The CA key is deleted once both certificates exist."""
    for name in ("common", "mysql", "redis", "login", "owners"):
        (private / name).mkdir()
    ca, ca_key = private / "common/ca.pem", private / "ca-key.pem"
    openssl("req", "-x509", *CURVE, "-days", days, "-subj", f"/CN={game} internal CA",
            "-addext", "basicConstraints=critical,CA:TRUE",
            "-addext", "keyUsage=critical,keyCertSign,cRLSign", "-addext", "subjectKeyIdentifier=hash",
            "-keyout", ca_key, "-out", ca)
    issue_cert(private / "mysql", ca, ca_key, mysql, days)
    issue_cert(private / "redis", ca, ca_key, redis, days)
    ca_key.unlink()
    for serial in private.rglob("*.srl"):
        serial.unlink()

    (private / "mysql/root.password").write_text(secrets.token_hex(32), encoding="ascii")
    for owner, database in databases.items():
        password = secrets.token_hex(32)
        (private / f"mysql/{owner}.password").write_text(password, encoding="ascii")
        (private / f"owners/{owner}.dsn").write_text(f"{database}:{password}@tcp({mysql}:3306)/{database}\n", encoding="ascii")
    password = secrets.token_hex(32)
    (private / "common/redis.password").write_text(password, encoding="ascii")
    digest = hashlib.sha256(password.encode("ascii")).hexdigest()
    (private / "redis/users.acl").write_text(
        f"user default off\nuser {game} on #{digest} ~{game}:* +ping +get +set +del +hello\n", encoding="ascii")
