"""Detection points for protected media.

This module only ever answers "is this protected?". There is no key
extraction, no license handling, and no decryption anywhere in this project.
When protection is found the answer is to stop, not to work around it.

Four independent detection points, because no single one is reliable:

1. MP4 protection boxes in the captured sample bytes.
2. License-server requests seen on the network.
3. Protection declarations inside a DASH or HLS manifest.
4. EME (Encrypted Media Extensions) use, observed in the browser.

Point 1 matters more than it looks. Measured on this machine, ffprobe reports
a CENC-encrypted MP4 as plain `avc1`/`mp4a` with no encryption field at all —
so trusting ffprobe alone would call protected media clean. The raw bytes do
carry `sinf`/`senc`/`tenc`/`pssh`, and a clear file carries none of them.
"""

from __future__ import annotations

from dataclasses import dataclass

PROTECTED_MESSAGE = "Protected media detected.\nDownload disabled."

# A signed CDN URL is not DRM. exp / pathsig / hmac / token / signature are
# ordinary access control on an otherwise unprotected file, and treating them
# as protection would mark every Vimeo stream PROTECTED. Nothing in this
# module inspects query parameters.

# ISO-BMFF boxes that only appear in protected content.
#   sinf/frma/schm/schi  protection scheme information
#   tenc/senc/saiz/saio  per-sample encryption
#   pssh                 DRM system specific header (Widevine, PlayReady)
#   encv/enca            encrypted video / audio sample entries
PROTECTION_BOXES = (
    b"pssh", b"sinf", b"schm", b"schi", b"tenc", b"senc", b"saiz", b"saio",
    b"encv", b"enca", b"frma",
)

# Substrings that mark a request to a DRM license endpoint.
LICENSE_URL_MARKERS = (
    "widevine", "playready", "fairplay", "clearkey", "licenseproxy",
    "/license", "getlicense", "license_url", "/drm/", "acquirelicense",
)

# Markers inside a manifest that declare encryption.
MANIFEST_PROTECTION_MARKERS = (
    "<contentprotection", "urn:mpeg:dash:mp4protection",
    "urn:uuid:edef8ba9",   # Widevine system id
    "urn:uuid:9a04f079",   # PlayReady system id
    "#ext-x-key",
    "#ext-x-session-key",
)

# HLS declares AES-128 for plain segment encryption, which is not DRM and is
# handled by any standard player. SAMPLE-AES is FairPlay territory.
HLS_DRM_METHODS = ("sample-aes", "sample-aes-ctr", "sample-aes-cenc")


@dataclass(frozen=True)
class ProtectionSignal:
    """One piece of evidence that a stream is protected."""

    detector: str
    detail: str

    def __str__(self) -> str:
        return f"{self.detector}: {self.detail}"


def scan_sample_for_protection(sample: bytes) -> ProtectionSignal | None:
    """Look for ISO-BMFF protection boxes in captured media bytes."""
    if not sample:
        return None
    found = sorted({box.decode() for box in PROTECTION_BOXES if box in sample})
    if not found:
        return None
    return ProtectionSignal("mp4-boxes", f"protection boxes present ({', '.join(found)})")


def looks_like_license_request(url: str, content_type: str = "") -> ProtectionSignal | None:
    """Flag a request that appears to target a DRM license server."""
    haystack = url.lower()
    for marker in LICENSE_URL_MARKERS:
        if marker in haystack:
            return ProtectionSignal("license-request", f"URL contains '{marker}'")
    if content_type.lower() in ("application/vnd.widevine.license", "application/x-playready"):
        return ProtectionSignal("license-request", f"content type '{content_type}'")
    return None


def scan_manifest_for_protection(text: str) -> ProtectionSignal | None:
    """Inspect a DASH MPD or HLS playlist for protection declarations."""
    if not text:
        return None
    lowered = text.lower()

    for marker in MANIFEST_PROTECTION_MARKERS:
        if marker not in lowered:
            continue
        if marker in ("#ext-x-key", "#ext-x-session-key"):
            # AES-128 is ordinary segment encryption, not DRM.
            if not any(method in lowered for method in HLS_DRM_METHODS):
                continue
            return ProtectionSignal("manifest", "HLS SAMPLE-AES key declared")
        return ProtectionSignal("manifest", f"manifest declares '{marker}'")
    return None


# Wraps the EME entry point to record that the page asked for a key system.
# It records and forwards; it never intercepts a key, a license, or a session.
EME_WATCH_SCRIPT = """
(() => {
  const nav = navigator;
  if (!nav || !nav.requestMediaKeySystemAccess) return;
  const original = nav.requestMediaKeySystemAccess.bind(nav);
  nav.requestMediaKeySystemAccess = function (keySystem, configs) {
    console.warn('[lecture-archive] EME requested: ' + keySystem);
    return original(keySystem, configs);
  };
})();
"""

EME_CONSOLE_PREFIX = "[lecture-archive] EME requested: "


def parse_eme_console_message(text: str) -> ProtectionSignal | None:
    """Turn the init script's console line back into a signal."""
    if not text.startswith(EME_CONSOLE_PREFIX):
        return None
    key_system = text[len(EME_CONSOLE_PREFIX):].strip() or "unknown"
    return ProtectionSignal("eme", f"page requested key system '{key_system}'")


# Older name, kept so existing imports keep working.
DrmSignal = ProtectionSignal
