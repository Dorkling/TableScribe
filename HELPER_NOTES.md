# HELPER_NOTES

Agent-maintained list of VERIFY-AT-RUNTIME items and open questions for the human owner.

## Open questions / VERIFY-AT-RUNTIME

1. **Discord local RPC handshake (SPEC section 10, VERIFY-AT-RUNTIME).** The
   authorize/authenticate handshake and token exchange used by
   StreamKit-compatible tools must be confirmed against current open-source
   implementations before `DiscordRPC` can be completed. Until verified,
   `DiscordRPC` raises `NotImplementedError` for the handshake and `SimRPC`
   carries all tests. `HELPER_DISCORD_CLIENT_ID` stays unset until then.

2. **Windows audio capture smoke test.** `WindowsLoopback` (pyaudiowpatch
   WASAPI loopback) and the sounddevice operator-mic capture are written but
   excluded from CI; the owner must smoke-test them manually on Windows
   (SPEC section 15, item 3).
