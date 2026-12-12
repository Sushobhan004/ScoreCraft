import base64
import hashlib
import io
import json
import os
import struct
import cbor2
import cv2
import numpy as np
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas


def b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64url_decode(s: str) -> bytes:
    pad = "=" * ((4 - len(s) % 4) % 4)
    return base64.urlsafe_b64decode(s + pad)


class VirtualWebAuthnDevice:
    """
    Real ECDSA P-256 FIDO2 authenticator simulator producing valid CBOR/COSE
    attestation and assertion objects verified by `webauthn`.
    """

    def __init__(self, rp_id: str = "localhost", origin: str = "https://localhost"):
        self.rp_id = rp_id
        self.origin = origin
        self.private_key = ec.generate_private_key(ec.SECP256R1())
        self.credential_id = os.urandom(32)
        self.sign_count = 0

    def _cose_public_key(self) -> bytes:
        nums = self.private_key.public_key().public_numbers()
        x_bytes = nums.x.to_bytes(32, "big")
        y_bytes = nums.y.to_bytes(32, "big")
        cose_map = {
            1: 2,      # kty: EC2
            3: -7,     # alg: ES256
            -1: 1,     # crv: P-256
            -2: x_bytes,
            -3: y_bytes,
        }
        return cbor2.dumps(cose_map)

    def register(self, options: dict) -> dict:
        challenge_b64 = options["challenge"]
        client_data = json.dumps(
            {
                "type": "webauthn.create",
                "challenge": challenge_b64,
                "origin": self.origin,
                "crossOrigin": False,
            }
        ).encode("utf-8")

        rp_hash = hashlib.sha256(self.rp_id.encode("utf-8")).digest()
        flags = 0x01 | 0x04 | 0x40  # UP | UV | AT
        sign_count_bytes = struct.pack(">I", self.sign_count)
        aaguid = b"\x00" * 16
        cred_id_len = struct.pack(">H", len(self.credential_id))
        cose_pub = self._cose_public_key()
        auth_data = rp_hash + bytes([flags]) + sign_count_bytes + aaguid + cred_id_len + self.credential_id + cose_pub

        att_obj = cbor2.dumps(
            {
                "fmt": "none",
                "attStmt": {},
                "authData": auth_data,
            }
        )
        cred_id_b64 = b64url_encode(self.credential_id)
        return {
            "id": cred_id_b64,
            "rawId": cred_id_b64,
            "type": "public-key",
            "response": {
                "attestationObject": b64url_encode(att_obj),
                "clientDataJSON": b64url_encode(client_data),
                "transports": ["internal"],
            },
        }

    def authenticate(self, options: dict) -> dict:
        self.sign_count += 1
        challenge_b64 = options["challenge"]
        client_data = json.dumps(
            {
                "type": "webauthn.get",
                "challenge": challenge_b64,
                "origin": self.origin,
                "crossOrigin": False,
            }
        ).encode("utf-8")

        rp_hash = hashlib.sha256(self.rp_id.encode("utf-8")).digest()
        flags = 0x01 | 0x04  # UP | UV
        auth_data = rp_hash + bytes([flags]) + struct.pack(">I", self.sign_count)
        client_hash = hashlib.sha256(client_data).digest()
        signature = self.private_key.sign(auth_data + client_hash, ec.ECDSA(hashes.SHA256()))

        cred_id_b64 = b64url_encode(self.credential_id)
        return {
            "id": cred_id_b64,
            "rawId": cred_id_b64,
            "type": "public-key",
            "response": {
                "authenticatorData": b64url_encode(auth_data),
                "clientDataJSON": b64url_encode(client_data),
                "signature": b64url_encode(signature),
                "userHandle": None,
            },
        }


def make_text_pdf(lines: list[str], num_pages: int = 1) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    for page_idx in range(num_pages):
        y = 740
        if page_idx == 0:
            for line in lines:
                c.drawString(60, y, line)
                y -= 20
        else:
            c.drawString(60, y, f"Continuation Page {page_idx + 1}")
        c.showPage()
    c.save()
    return buf.getvalue()


def make_omr_bubble_pdf(selections: dict[int, list[str]], total_questions: int = 4) -> bytes:
    """
    Generate a crisp OMR bubble sheet image wrapped in a PDF so OpenCV's
    contour/circle fill detector extracts marked, blank, and multiple bubbles.
    """
    width, height = 1000, 1200
    img = np.full((height, width, 3), 255, dtype=np.uint8)
    letters = ["A", "B", "C", "D"]

    for q in range(1, total_questions + 1):
        cy = 180 + (q - 1) * 140
        cv2.putText(img, f"Q{q}", (80, cy + 10), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 0, 0), 2)
        chosen = set(selections.get(q, []))
        for opt_idx, letter_opt in enumerate(letters):
            cx = 260 + opt_idx * 150
            radius = 24
            if letter_opt in chosen:
                cv2.circle(img, (cx, cy), radius, (15, 15, 15), -1)
            else:
                cv2.circle(img, (cx, cy), radius, (20, 20, 20), 3)

    import pymupdf

    ok, png = cv2.imencode(".png", img)
    assert ok
    doc = pymupdf.open()
    page = doc.new_page(width=width, height=height)
    page.insert_image(pymupdf.Rect(0, 0, width, height), stream=png.tobytes())
    pdf_bytes = doc.tobytes()
    doc.close()
    return pdf_bytes


def authenticate_client_with_csrf(client, user, device: VirtualWebAuthnDevice, ip: str = "198.51.100.10", password: str = "StrongPass!12345"):
    if "mcq_csrf" not in client.cookies:
        client.get("/api/v1/auth/csrf", REMOTE_ADDR=ip)
    csrf = client.cookies["mcq_csrf"].value

    r1 = client.post(
        "/api/v1/auth/login",
        {"username": user.username, "password": password},
        format="json",
        REMOTE_ADDR=ip,
        HTTP_X_CSRFTOKEN=csrf,
    )
    assert r1.status_code == 200, r1.content
    d1 = r1.json()["data"]
    assertion = device.authenticate(d1["webauthn_options"])
    r2 = client.post(
        "/api/v1/auth/webauthn/login/verify",
        {"preauth_token": d1["preauth_token"], "credential": assertion},
        format="json",
        REMOTE_ADDR=ip,
        HTTP_X_CSRFTOKEN=csrf,
    )
    assert r2.status_code == 200, r2.content
    if "mcq_csrf" in r2.cookies:
        csrf = r2.cookies["mcq_csrf"].value
    return r2, csrf
