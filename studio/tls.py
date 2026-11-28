
"""Use system trust when a python.org installation has no bundled CA file."""
import ssl
from pathlib import Path

def tls_context():
    if ssl.get_default_verify_paths().cafile is None and Path('/etc/ssl/cert.pem').is_file():
        return ssl.create_default_context(cafile='/etc/ssl/cert.pem')
    return ssl.create_default_context()
