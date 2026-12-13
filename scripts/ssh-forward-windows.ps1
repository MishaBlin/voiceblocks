$ErrorActionPreference = 'Stop'

# Run this on Windows. The Fabric mod keeps its localhost-only WebSocket;
# SSH carries that connection to the Mac Docker host.
$mac = if ($env:VOICEBLOCKS_MAC_SSH) { $env:VOICEBLOCKS_MAC_SSH } else { throw 'Set VOICEBLOCKS_MAC_SSH to user@mac-host' }
$port = if ($env:VOICEBLOCKS_BRIDGE_PORT) { $env:VOICEBLOCKS_BRIDGE_PORT } else { '8765' }

ssh -N -T `
  -o ExitOnForwardFailure=yes `
  -o ServerAliveInterval=30 `
  -o ServerAliveCountMax=3 `
  -L "127.0.0.1:${port}:127.0.0.1:${port}" `
  $mac
