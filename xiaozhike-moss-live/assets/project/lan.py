"""Choose a private local interface without asking for IP addresses."""
import ipaddress
import os
import socket
import subprocess
from board import Stop

NETWORKS = tuple(map(ipaddress.ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
# Read adapter metadata only. No SSID, Wi-Fi credentials or external probes.
QUERY = r"""
$ErrorActionPreference = 'Stop'
$up = @(Get-NetAdapter -Physical | Where-Object { $_.Status -eq 'Up' } |
    Select-Object -ExpandProperty ifIndex)
$routes = @(Get-NetRoute -AddressFamily IPv4 -DestinationPrefix '0.0.0.0/0' |
    Where-Object { $_.ifIndex -in $up -and $_.NextHop -ne '0.0.0.0' })
$ips = @(Get-NetIPAddress -AddressFamily IPv4 -AddressState Preferred |
    Where-Object { -not $_.SkipAsSource })
foreach ($route in $routes) {
    $cost = [int]$route.RouteMetric + [int]$route.InterfaceMetric
    foreach ($ip in $ips) {
        if ($ip.InterfaceIndex -eq $route.ifIndex) {
            Write-Output "$cost $($ip.IPAddress)"
        }
    }
}
"""


def local(ip):
    return any(ipaddress.IPv4Address(ip) in net for net in NETWORKS)


def routes():
    if os.name == "nt":
        try:
            data = subprocess.check_output(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", QUERY],
                timeout=15, stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
            return [(int(cost), ip) for cost, ip in (line.split() for line in data.decode("ascii").splitlines()
                                                      if line.strip())]
        except (OSError, subprocess.SubprocessError, ValueError):
            pass
    return [(0, item[4][0]) for item in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)]


def choose_host(port):
    ranked = sorted({(cost, ip) for cost, ip in routes() if local(ip)})
    if not ranked:
        raise Stop("未找到家庭网络。请让电脑连上与机器人互通的路由器后重试。")
    best, host = ranked[0]
    if any(cost == best and other != host for cost, other in ranked):
        raise Stop("电脑有多个同优先级网络。请暂时只保留与机器人互通的网络后重试。")
    try:
        with socket.socket() as sock:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            sock.bind((host, port))
    except OSError:
        raise Stop("语音中转端口不可用。请关闭已开的中转窗口，检查网络后重试。") from None
    return host
