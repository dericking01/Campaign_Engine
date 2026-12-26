# Documented dependency security exceptions

Accepted temporarily; each needs a **major** upgrade, which requires owner
approval (Phase 3-4 brief). CI ignores exactly these IDs/packages and fails
on anything new. Every entry stays on the release checklist until removed.

| Package | Advisory | Why not fixed now | Exposure / mitigation |
|---|---|---|---|
| starlette 0.52.1 | PYSEC-2026-161, -248, -249, -2280, -2281 | fixes only in starlette 1.x (needs a new FastAPI major) | Host/path-based URL reconstruction: app never builds redirects or links from `request.url`; nginx fixes `server_name`. Windows UNC (`StaticFiles`): not served, Linux. Method dispatch on `HTTPEndpoint`: not used. Urlencoded form limits: only the login form is urlencoded, nginx caps body size. |
| python-jose 3.5.0 | PYSEC-2026-4298 (CVE-2026-85394) | no fixed release; replacement (PyJWT) is an auth library swap | Requires an asymmetric public key used as HMAC key. Engine signs/verifies HS256 with a symmetric secret and pins `algorithms=["HS256"]` - not exploitable. |
| ecdsa 0.19.2 | PYSEC-2026-1325 (CVE-2024-23342) | no fix upstream; transitive (python-jose) | Timing attack on ECDSA *signing*; the engine never signs with ECDSA. |
| next 14.2.35 (+ bundled postcss) | npm critical/high (Image Optimizer DoS, RSC deserialization DoS, rewrite smuggling, postcss) | fixes in next 16.x (major) | No `remotePatterns`/image optimizer use, no rewrites in next.config, portal behind nginx + auth; still recommended for upgrade. |
