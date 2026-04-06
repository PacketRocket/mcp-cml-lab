"""MCP server for Cisco Modeling Labs 2.9."""

from __future__ import annotations

import json
import os
import time
from typing import Any

from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions
from mcp.server.fastmcp import FastMCP
from pydantic import AnyHttpUrl
from virl2_client import ClientLibrary

from mcp_cml_lab.auth import CmlOAuthProvider

_oauth_client_id = os.environ.get("MCP_OAUTH_CLIENT_ID", "")
_oauth_client_secret = os.environ.get("MCP_OAUTH_CLIENT_SECRET", "")
_mcp_server_url = os.environ.get("MCP_SERVER_URL", "http://localhost:8900")

_auth_kwargs: dict[str, Any] = {}
if _oauth_client_id and _oauth_client_secret:
    _auth_kwargs["auth_server_provider"] = CmlOAuthProvider(
        _oauth_client_id, _oauth_client_secret
    )
    _auth_kwargs["auth"] = AuthSettings(
        issuer_url=AnyHttpUrl(_mcp_server_url),
        resource_server_url=AnyHttpUrl(_mcp_server_url),
        required_scopes=["cml"],
        client_registration_options=ClientRegistrationOptions(
            enabled=True,
            valid_scopes=["cml"],
            default_scopes=["cml"],
        ),
    )

mcp = FastMCP(
    "cml-lab",
    host=os.environ.get("MCP_HOST", "0.0.0.0"),
    port=int(os.environ.get("MCP_PORT", "8900")),
    **_auth_kwargs,
)

_client_big: ClientLibrary | None = None
_client_small: ClientLibrary | None = None

# Node types suitable for the small CML (lightweight nodes only)
_SMALL_CML_NODE_TYPES = {
    "alpine",
    "iol",
    "iol-xe",
    "iosvl2",
    "unmanaged_switch",
    "external_connector",
}


def _get_client(server: str = "big") -> ClientLibrary:
    global _client_big, _client_small
    if server == "small":
        if _client_small is None:
            url = os.environ.get("CML_SMALL_URL", "")
            user = os.environ.get("CML_USER", "admin")
            password = os.environ.get("CML_PASS", "")
            ssl_verify = os.environ.get("CML_SSL_VERIFY", "false").lower() not in (
                "false",
                "0",
                "no",
            )
            if not url:
                raise ValueError("CML_SMALL_URL environment variable is required")
            if not password:
                raise ValueError("CML_PASS environment variable is required")
            _client_small = ClientLibrary(url, user, password, ssl_verify=ssl_verify)
        return _client_small
    else:
        if _client_big is None:
            url = os.environ.get("CML_URL", "")
            user = os.environ.get("CML_USER", "admin")
            password = os.environ.get("CML_PASS", "")
            ssl_verify = os.environ.get("CML_SSL_VERIFY", "false").lower() not in (
                "false",
                "0",
                "no",
            )
            if not url:
                raise ValueError("CML_URL environment variable is required")
            if not password:
                raise ValueError("CML_PASS environment variable is required")
            _client_big = ClientLibrary(url, user, password, ssl_verify=ssl_verify)
        return _client_big


_lab_server_cache: dict[str, str] = {}


def _get_lab(lab_id: str):
    """Find and join a lab by ID, auto-detecting which CML server has it."""
    # Check cache first
    if lab_id in _lab_server_cache:
        client = _get_client(_lab_server_cache[lab_id])
        return client.join_existing_lab(lab_id)
    for server in ("big", "small"):
        try:
            client = _get_client(server)
            lab = client.join_existing_lab(lab_id)
            _lab_server_cache[lab_id] = server
            return lab
        except Exception:
            continue
    raise ValueError(f"Lab {lab_id} not found on either CML server")


def _get_lab_server(lab_id: str) -> str:
    """Return which server ("big" or "small") owns a lab."""
    if lab_id not in _lab_server_cache:
        _get_lab(lab_id)  # populates cache
    return _lab_server_cache[lab_id]


def _node_bounds(
    nodes: list, padding: int = 0, title_height: int = 10
) -> tuple[int, int, int, int]:
    """Calculate bounding box (x1, y1, width, height) enclosing a list of nodes.

    CML annotation API: x1,y1 = position, x2 = WIDTH, y2 = HEIGHT.
    Uses tight margins: 15px on each side of outermost node centers,
    plus title_height above for the zone label.
    """
    xs = [n.x for n in nodes]
    ys = [n.y for n in nodes]
    pad = 40 + padding
    x1 = min(xs) - pad
    y1 = min(ys) - pad - title_height
    width = (max(xs) + pad) - x1
    height = (max(ys) + pad) - y1
    return (x1, y1, width, height)


# ---------------------------------------------------------------------------
# System
# ---------------------------------------------------------------------------


@mcp.tool()
def system_info(server: str = "big") -> dict[str, Any]:
    """Get CML server system information and diagnostics.

    Args:
        server: Which CML server to query — "big" (UCS, 192.168.137.200)
                or "small" (lightweight, 192.168.137.201, always on).
    """
    client = _get_client(server)
    diag = client.get_diagnostics()
    return {
        "server": server,
        "host": client.get_host(),
        "diagnostics": json.loads(diag) if isinstance(diag, str) else diag,
    }


# ---------------------------------------------------------------------------
# Labs
# ---------------------------------------------------------------------------


@mcp.tool()
def lab_list(server: str = "all") -> list[dict[str, Any]]:
    """List all labs on CML server(s).

    Args:
        server: "big", "small", or "all" (default) to list from both servers.
    """
    results = []
    servers = ["big", "small"] if server == "all" else [server]
    for srv in servers:
        try:
            client = _get_client(srv)
            for lab in client.all_labs():
                results.append({
                    "id": lab.id,
                    "title": lab.title,
                    "description": lab.description,
                    "state": lab.state(),
                    "node_count": len(lab.nodes()),
                    "link_count": len(lab.links()),
                    "server": srv,
                })
        except Exception:
            continue
    return results


@mcp.tool()
def lab_get(lab_id: str) -> dict[str, Any]:
    """Get detailed information about a specific lab.

    Returns node x,y positions on the canvas. Use these coordinates as
    reference when placing annotations. CML canvas coordinate system:
    - Origin (0,0) is top-left
    - X increases to the right, Y increases downward
    - Node icons are approximately 50x50 pixels centered on (x, y)
    - Node labels appear ~20px below the icon
    - To enclose a node in a rectangle, use approximately:
      (x-40, y-30) to (x+40, y+35) for a single node
    - Always call lab_get first before creating annotations to get
      actual node positions
    """
    lab = _get_lab(lab_id)
    return {
        "id": lab.id,
        "title": lab.title,
        "description": lab.description,
        "notes": lab.notes or "",
        "state": lab.state(),
        "nodes": [
            {
                "id": n.id,
                "label": n.label,
                "node_definition": n.node_definition,
                "state": n.state,
                "x": n.x,
                "y": n.y,
                "interfaces": [
                    {
                        "id": i.id,
                        "label": i.label,
                        "slot": i.slot,
                        "state": i.state,
                        "type": i.type,
                    }
                    for i in n.interfaces()
                ],
            }
            for n in lab.nodes()
        ],
        "links": [
            {
                "id": l.id,
                "state": l.state,
                "node_a": l.node_a.label,
                "node_b": l.node_b.label,
                "interface_a": l.interface_a.label if l.interface_a else None,
                "interface_b": l.interface_b.label if l.interface_b else None,
            }
            for l in lab.links()
        ],
    }


@mcp.tool()
def lab_create(
    title: str, description: str = "", notes: str = "", server: str = "big"
) -> dict[str, Any]:
    """Create a new empty lab.

    Args:
        title: Lab title.
        description: Lab description.
        notes: Lab notes (markdown lab guide).
        server: "big" (UCS CML, for heavy nodes like CSR1000v, IOSXRv, NX-OS,
                ASAv, Cat8000v, Cat9000v) or "small" (lightweight CML, always on,
                for alpine, IOL, IOL-XE, IOSvL2, unmanaged_switch,
                external_connector, and containers only).
    """
    client = _get_client(server)
    lab = client.create_lab(title)
    if description:
        lab.description = description
    if notes:
        lab.notes = notes
    return {"id": lab.id, "title": lab.title, "server": server}


@mcp.tool()
def lab_delete(lab_id: str) -> str:
    """Delete a lab. The lab must be stopped and wiped first."""
    for server in ("big", "small"):
        try:
            client = _get_client(server)
            client.remove_lab(lab_id)
            return f"Lab {lab_id} deleted from {server} CML"
        except Exception:
            continue
    raise ValueError(f"Lab {lab_id} not found on either CML server")


@mcp.tool()
def lab_start(lab_id: str) -> str:
    """Start all nodes in a lab."""
    lab = _get_lab(lab_id)
    lab.start()
    return f"Lab {lab_id} started"


@mcp.tool()
def lab_stop(lab_id: str) -> str:
    """Stop all nodes in a lab."""
    lab = _get_lab(lab_id)
    lab.stop()
    return f"Lab {lab_id} stopped"


@mcp.tool()
def lab_wipe(lab_id: str) -> str:
    """Wipe all nodes in a lab (reset to clean state). Lab must be stopped first."""
    lab = _get_lab(lab_id)
    lab.wipe()
    return f"Lab {lab_id} wiped"


@mcp.tool()
def lab_download(lab_id: str) -> str:
    """Download a lab topology as YAML."""
    lab = _get_lab(lab_id)
    return lab.download()


@mcp.tool()
def lab_import(
    topology_yaml: str, title: str | None = None, server: str = "big"
) -> dict[str, Any]:
    """Import a lab from a YAML topology string.

    Args:
        topology_yaml: YAML topology string.
        title: Optional lab title override.
        server: "big" or "small" CML server to import into.
    """
    client = _get_client(server)
    lab = client.import_lab(topology_yaml, title=title)
    return {"id": lab.id, "title": lab.title, "server": server}


# ---------------------------------------------------------------------------
# Nodes
# ---------------------------------------------------------------------------


@mcp.tool()
def node_create(
    lab_id: str,
    label: str,
    node_definition: str,
    x: int = 0,
    y: int = 0,
    image_definition: str | None = None,
    ram: int | None = None,
    cpus: int | None = None,
    boot_disk_size: int | None = None,
    data_volume: int | None = None,
    config: str | None = None,
    populate_interfaces: bool = False,
    tags: list[str] | None = None,
) -> dict[str, Any]:
    """Create a new node in a lab.

    The x,y coordinates set the node's center position on the canvas.
    Node icons are approximately 50x50px with a label ~20px below.
    Space nodes at least 150px apart for clean layouts.

    Common node_definition values: iosv, iosvl2, csr1000v, iosxrv9000, nxosv9000,
    asav, cat8000v, cat9000v, alpine, ubuntu, server, desktop, unmanaged_switch,
    external_connector, iol-xe, iol.
    """
    lab = _get_lab(lab_id)
    node = lab.create_node(
        label, node_definition, x=x, y=y, populate_interfaces=populate_interfaces
    )
    if image_definition:
        node.image_definition = image_definition
    if ram is not None:
        node.ram = ram
    if cpus is not None:
        node.cpus = cpus
    if boot_disk_size is not None:
        node.boot_disk_size = boot_disk_size
    if data_volume is not None:
        node.data_volume = data_volume
    if config is not None:
        node.config = config
    if tags:
        for tag in tags:
            node.add_tag(tag)
    return {
        "id": node.id,
        "label": node.label,
        "node_definition": node.node_definition,
        "state": node.state,
    }


@mcp.tool()
def node_delete(lab_id: str, node_id: str) -> str:
    """Delete a node from a lab. Node must be stopped and wiped first."""
    lab = _get_lab(lab_id)
    node = lab.get_node_by_id(node_id)
    lab.remove_node(node)
    return f"Node {node_id} deleted"


@mcp.tool()
def node_start(lab_id: str, node_id: str) -> str:
    """Start a specific node."""
    lab = _get_lab(lab_id)
    node = lab.get_node_by_id(node_id)
    node.start()
    return f"Node {node_id} started"


@mcp.tool()
def node_stop(lab_id: str, node_id: str) -> str:
    """Stop a specific node."""
    lab = _get_lab(lab_id)
    node = lab.get_node_by_id(node_id)
    node.stop()
    return f"Node {node_id} stopped"


@mcp.tool()
def node_wipe(lab_id: str, node_id: str) -> str:
    """Wipe a specific node to clean state."""
    lab = _get_lab(lab_id)
    node = lab.get_node_by_id(node_id)
    node.wipe()
    return f"Node {node_id} wiped"


@mcp.tool()
def node_get(lab_id: str, node_id: str) -> dict[str, Any]:
    """Get detailed information about a specific node."""
    lab = _get_lab(lab_id)
    node = lab.get_node_by_id(node_id)
    return {
        "id": node.id,
        "label": node.label,
        "node_definition": node.node_definition,
        "image_definition": node.image_definition,
        "state": node.state,
        "config": node.config,
        "x": node.x,
        "y": node.y,
        "ram": node.ram,
        "cpus": node.cpus,
        "boot_disk_size": node.boot_disk_size,
        "data_volume": node.data_volume,
        "tags": node.tags(),
        "interfaces": [
            {
                "id": i.id,
                "label": i.label,
                "slot": i.slot,
                "state": i.state,
                "type": i.type,
            }
            for i in node.interfaces()
        ],
    }


@mcp.tool()
def node_extract_config(lab_id: str, node_id: str) -> str:
    """Extract the running configuration from a booted node."""
    lab = _get_lab(lab_id)
    node = lab.get_node_by_id(node_id)
    return node.extract_configuration()


@mcp.tool()
def node_set_config(lab_id: str, node_id: str, config: str) -> str:
    """Set the startup configuration for a node."""
    lab = _get_lab(lab_id)
    node = lab.get_node_by_id(node_id)
    node.config = config
    return f"Config set for node {node_id}"


@mcp.tool()
def node_add_tag(lab_id: str, node_id: str, tag: str) -> str:
    """Add a tag to a node."""
    lab = _get_lab(lab_id)
    node = lab.get_node_by_id(node_id)
    node.add_tag(tag)
    return f"Tag '{tag}' added to node {node_id}"


@mcp.tool()
def node_remove_tag(lab_id: str, node_id: str, tag: str) -> str:
    """Remove a tag from a node."""
    lab = _get_lab(lab_id)
    node = lab.get_node_by_id(node_id)
    node.remove_tag(tag)
    return f"Tag '{tag}' removed from node {node_id}"


# ---------------------------------------------------------------------------
# Console access
# ---------------------------------------------------------------------------


@mcp.tool()
def node_console_key(lab_id: str, node_id: str) -> dict[str, Any]:
    """Get the console key/URL for accessing a node's console.

    Returns the console URL that can be used to connect to the node's serial console.
    The node must be running.
    """
    lab = _get_lab(lab_id)
    client = _get_client(_get_lab_server(lab_id))
    host = client.get_host()
    node = lab.get_node_by_id(node_id)
    return {
        "node_id": node.id,
        "label": node.label,
        "console_url": f"https://{host}/lab/{lab.id}/node/{node.id}/console",
        "state": node.state,
    }


# ---------------------------------------------------------------------------
# Command execution (pyATS)
# ---------------------------------------------------------------------------


@mcp.tool()
def node_run_command(lab_id: str, node_id: str, command: str) -> str:
    """Execute a show command on a running node and return the output.

    Uses pyATS to connect to the node via SSH/telnet and run the command.
    The node must be booted and reachable. Works with IOS, IOS-XE, IOS-XR,
    NX-OS, and ASA devices.

    Examples: "show ip route", "show running-config", "show ip ospf neighbor",
    "show ip bgp summary", "show interfaces brief"

    Args:
        lab_id: Lab ID containing the node.
        node_id: Node ID to execute the command on.
        command: The show/exec command to run (e.g. "show ip route").
    """
    lab = _get_lab(lab_id)
    lab.sync_pyats()
    node = lab.get_node_by_id(node_id)
    try:
        return node.run_pyats_command(command)
    finally:
        lab.cleanup_pyats_connections()


@mcp.tool()
def node_run_config_command(lab_id: str, node_id: str, command: str) -> str:
    """Execute a configuration command on a running node.

    Uses pyATS to connect and enter config mode. Supports multi-line
    config by separating commands with newlines.

    Examples:
    - "interface GigabitEthernet0/1\\nip address 10.0.0.1 255.255.255.0\\nno shutdown"
    - "router ospf 1\\nnetwork 10.0.0.0 0.0.0.255 area 0"

    Args:
        lab_id: Lab ID containing the node.
        node_id: Node ID to configure.
        command: Config command(s), use newlines for multiple lines.
    """
    lab = _get_lab(lab_id)
    lab.sync_pyats()
    node = lab.get_node_by_id(node_id)
    try:
        return node.run_pyats_config_command(command)
    finally:
        lab.cleanup_pyats_connections()


# ---------------------------------------------------------------------------
# Interfaces
# ---------------------------------------------------------------------------


@mcp.tool()
def interface_create(
    lab_id: str, node_id: str, slot: int | None = None
) -> dict[str, Any]:
    """Create a new interface on a node."""
    lab = _get_lab(lab_id)
    node = lab.get_node_by_id(node_id)
    iface = lab.create_interface(node, slot=slot)
    return {
        "id": iface.id,
        "label": iface.label,
        "slot": iface.slot,
        "type": iface.type,
    }


@mcp.tool()
def interface_delete(lab_id: str, node_id: str, interface_id: str) -> str:
    """Delete an interface from a node."""
    lab = _get_lab(lab_id)
    node = lab.get_node_by_id(node_id)
    iface = None
    for i in node.interfaces():
        if i.id == interface_id:
            iface = i
            break
    if iface is None:
        raise ValueError(f"Interface {interface_id} not found on node {node_id}")
    lab.remove_interface(iface)
    return f"Interface {interface_id} deleted"


@mcp.tool()
def interface_up(lab_id: str, node_id: str, interface_id: str) -> str:
    """Bring an interface up."""
    lab = _get_lab(lab_id)
    node = lab.get_node_by_id(node_id)
    for i in node.interfaces():
        if i.id == interface_id:
            i.bring_up()
            return f"Interface {interface_id} brought up"
    raise ValueError(f"Interface {interface_id} not found on node {node_id}")


@mcp.tool()
def interface_down(lab_id: str, node_id: str, interface_id: str) -> str:
    """Shut down an interface."""
    lab = _get_lab(lab_id)
    node = lab.get_node_by_id(node_id)
    for i in node.interfaces():
        if i.id == interface_id:
            i.shutdown()
            return f"Interface {interface_id} shut down"
    raise ValueError(f"Interface {interface_id} not found on node {node_id}")


# ---------------------------------------------------------------------------
# Links
# ---------------------------------------------------------------------------


@mcp.tool()
def link_create(
    lab_id: str,
    node_a_id: str,
    node_b_id: str,
    interface_a_id: str | None = None,
    interface_b_id: str | None = None,
) -> dict[str, Any]:
    """Create a link between two nodes.

    If interface IDs are not provided, uses connect_two_nodes which
    automatically creates interfaces and a link.
    """
    lab = _get_lab(lab_id)
    node_a = lab.get_node_by_id(node_a_id)
    node_b = lab.get_node_by_id(node_b_id)

    if interface_a_id and interface_b_id:
        iface_a = None
        iface_b = None
        for i in node_a.interfaces():
            if i.id == interface_a_id:
                iface_a = i
                break
        for i in node_b.interfaces():
            if i.id == interface_b_id:
                iface_b = i
                break
        if iface_a is None:
            raise ValueError(
                f"Interface {interface_a_id} not found on node {node_a_id}"
            )
        if iface_b is None:
            raise ValueError(
                f"Interface {interface_b_id} not found on node {node_b_id}"
            )
        link = lab.create_link(iface_a, iface_b)
    else:
        link = lab.connect_two_nodes(node_a, node_b)

    return {
        "id": link.id,
        "node_a": link.node_a.label,
        "node_b": link.node_b.label,
        "state": link.state,
    }


@mcp.tool()
def link_delete(lab_id: str, link_id: str) -> str:
    """Delete a link from a lab."""
    lab = _get_lab(lab_id)
    link = None
    for l in lab.links():
        if l.id == link_id:
            link = l
            break
    if link is None:
        raise ValueError(f"Link {link_id} not found")
    lab.remove_link(link)
    return f"Link {link_id} deleted"


# ---------------------------------------------------------------------------
# Node & Image Definitions
# ---------------------------------------------------------------------------


@mcp.tool()
def node_definitions_list(server: str = "big") -> list[dict[str, Any]]:
    """List all available node definitions (device types).

    Args:
        server: "big" or "small" CML server.
    """
    client = _get_client(server)
    return client.definitions.node_definitions()


@mcp.tool()
def image_definitions_list(server: str = "big") -> list[dict[str, Any]]:
    """List all available image definitions.

    Args:
        server: "big" or "small" CML server.
    """
    client = _get_client(server)
    return client.definitions.image_definitions()


@mcp.tool()
def image_definitions_for_node(
    node_definition_id: str, server: str = "big"
) -> list[dict[str, Any]]:
    """List image definitions available for a specific node type.

    Args:
        server: "big" or "small" CML server.
    """
    client = _get_client(server)
    return client.definitions.image_definitions_for_node_definition(
        node_definition_id
    )


@mcp.tool()
def image_upload(
    filename: str, rename: str | None = None, server: str = "big"
) -> str:
    """Upload a disk image file (qcow2, etc.) to the CML server.

    The file must be accessible on the local filesystem.

    Args:
        server: "big" or "small" CML server.
    """
    client = _get_client(server)
    client.definitions.upload_image_file(filename, rename=rename)
    return f"Image file '{filename}' uploaded to {server} CML"


@mcp.tool()
def image_file_list(server: str = "big") -> list[str]:
    """List all uploaded image files on the server.

    Args:
        server: "big" or "small" CML server.
    """
    client = _get_client(server)
    return client.definitions.download_image_file_list()


@mcp.tool()
def image_definition_create(
    image_id: str,
    node_definition_id: str,
    label: str,
    disk_image: str,
    server: str = "big",
) -> str:
    """Create a new image definition linking a disk image to a node type.

    Args:
        server: "big" or "small" CML server.
    """
    client = _get_client(server)
    client.definitions.create_image_definition(
        image_id, node_definition_id, label, disk_image
    )
    return f"Image definition '{image_id}' created on {server} CML"


@mcp.tool()
def image_definition_delete(definition_id: str, server: str = "big") -> str:
    """Delete an image definition.

    Args:
        server: "big" or "small" CML server.
    """
    client = _get_client(server)
    client.definitions.remove_image_definition(definition_id)
    return f"Image definition '{definition_id}' deleted from {server} CML"


@mcp.tool()
def node_definition_upload(
    definition_id: str, body: str, server: str = "big"
) -> str:
    """Upload or update a node definition (YAML).

    Args:
        server: "big" or "small" CML server.
    """
    client = _get_client(server)
    client.definitions.upload_node_definition(definition_id, body)
    return f"Node definition '{definition_id}' uploaded to {server} CML"


@mcp.tool()
def node_definition_delete(definition_id: str, server: str = "big") -> str:
    """Delete a node definition.

    Args:
        server: "big" or "small" CML server.
    """
    client = _get_client(server)
    client.definitions.remove_node_definition(definition_id)
    return f"Node definition '{definition_id}' deleted from {server} CML"


# ---------------------------------------------------------------------------
# L3 Addresses
# ---------------------------------------------------------------------------


@mcp.tool()
def lab_l3_addresses(lab_id: str) -> list[dict[str, Any]]:
    """Get Layer 3 (IP) addresses discovered on all nodes in a lab."""
    lab = _get_lab(lab_id)
    lab.sync_layer3_addresses()
    results = []
    for node in lab.nodes():
        for iface in node.interfaces():
            ipv4 = getattr(iface, "discovered_ipv4", None)
            ipv6 = getattr(iface, "discovered_ipv6", None)
            if ipv4 or ipv6:
                results.append(
                    {
                        "node": node.label,
                        "interface": iface.label,
                        "ipv4": ipv4,
                        "ipv6": ipv6,
                    }
                )
    return results


# ---------------------------------------------------------------------------
# Lab notes & description (lab guide)
# ---------------------------------------------------------------------------


@mcp.tool()
def lab_notes_get(lab_id: str) -> dict[str, str]:
    """Get the lab notes (markdown lab guide) and description."""
    lab = _get_lab(lab_id)
    return {
        "notes": lab.notes or "",
        "description": lab.description or "",
    }


@mcp.tool()
def lab_notes_set(
    lab_id: str,
    notes: str | None = None,
    description: str | None = None,
) -> str:
    """Set the lab notes (markdown lab guide) and/or description.

    The notes field supports full markdown and is used as the lab guide
    displayed in the CML UI. Use it for step-by-step instructions,
    topology documentation, task checklists, etc.
    """
    lab = _get_lab(lab_id)
    if notes is not None:
        lab.notes = notes
    if description is not None:
        lab.description = description
    return f"Lab {lab_id} notes/description updated"


# ---------------------------------------------------------------------------
# Annotations
# ---------------------------------------------------------------------------


@mcp.tool()
def annotation_list(lab_id: str) -> list[dict[str, Any]]:
    """List all annotations in a lab."""
    lab = _get_lab(lab_id)
    results = []
    for a in lab.annotations():
        info: dict[str, Any] = {
            "id": a.id,
            "type": a.type,
            "x1": a.x1,
            "y1": a.y1,
            "color": a.color,
            "border_color": a.border_color,
            "thickness": a.thickness,
            "z_index": a.z_index,
        }
        if hasattr(a, "x2"):
            info["x2"] = a.x2
            info["y2"] = a.y2
        if hasattr(a, "text_content"):
            info["text_content"] = a.text_content
        if hasattr(a, "rotation"):
            info["rotation"] = a.rotation
        results.append(info)
    return results


@mcp.tool()
def annotation_create_rectangle(
    lab_id: str,
    x1: int,
    y1: int,
    width: int,
    height: int,
    color: str = "#FFFFFFFF",
    border_color: str = "#808080FF",
    border_style: str = "",
    thickness: int = 1,
    border_radius: int = 0,
    rotation: int = 0,
    z_index: int = 0,
) -> dict[str, Any]:
    """Create a rectangle annotation on the lab canvas.

    IMPORTANT: CML uses x1,y1 as position and x2,y2 as WIDTH,HEIGHT
    (not absolute coordinates). This tool accepts width/height directly.

    border_style: "" (solid), "2,2" (dotted), "4,2" (dashed).
    Colors are hex RGBA (e.g. "#FF0000FF" for red, "#0000FF40" for
    semi-transparent blue).
    Use z_index=-1 to place behind nodes, z_index=1+ for foreground.
    """
    lab = _get_lab(lab_id)
    a = lab.create_annotation(
        "rectangle",
        x1=x1,
        y1=y1,
        x2=width,
        y2=height,
        color=color,
        border_color=border_color,
        border_style=border_style,
        thickness=thickness,
        border_radius=border_radius,
        rotation=rotation,
        z_index=z_index,
    )
    return {"id": a.id, "type": "rectangle"}


@mcp.tool()
def annotation_create_ellipse(
    lab_id: str,
    x1: int,
    y1: int,
    width: int,
    height: int,
    color: str = "#FFFFFFFF",
    border_color: str = "#808080FF",
    border_style: str = "",
    thickness: int = 1,
    rotation: int = 0,
    z_index: int = 0,
) -> dict[str, Any]:
    """Create an ellipse annotation on the lab canvas.

    CML uses x2,y2 as WIDTH,HEIGHT. This tool accepts width/height directly.
    """
    lab = _get_lab(lab_id)
    a = lab.create_annotation(
        "ellipse",
        x1=x1,
        y1=y1,
        x2=width,
        y2=height,
        color=color,
        border_color=border_color,
        border_style=border_style,
        thickness=thickness,
        rotation=rotation,
        z_index=z_index,
    )
    return {"id": a.id, "type": "ellipse"}


@mcp.tool()
def annotation_create_line(
    lab_id: str,
    x1: int,
    y1: int,
    x2: int,
    y2: int,
    color: str = "#808080FF",
    border_color: str = "#808080FF",
    border_style: str = "",
    thickness: int = 2,
    line_start: str | None = None,
    line_end: str | None = None,
    z_index: int = 0,
) -> dict[str, Any]:
    """Create a line annotation on the lab canvas.

    Call lab_get first to get node positions. Use node (x,y) coordinates
    directly for line endpoints to point at node centers.

    line_start/line_end: None, "arrow", "square", or "circle".
    """
    lab = _get_lab(lab_id)
    kwargs: dict[str, Any] = dict(
        x1=x1,
        y1=y1,
        x2=x2,
        y2=y2,
        color=color,
        border_color=border_color,
        border_style=border_style,
        thickness=thickness,
        z_index=z_index,
    )
    if line_start is not None:
        kwargs["line_start"] = line_start
    if line_end is not None:
        kwargs["line_end"] = line_end
    a = lab.create_annotation("line", **kwargs)
    return {"id": a.id, "type": "line"}


@mcp.tool()
def annotation_create_text(
    lab_id: str,
    x1: int,
    y1: int,
    text_content: str,
    color: str = "#808080FF",
    border_color: str = "#00000000",
    text_font: str = "sans-serif",
    text_size: int = 14,
    text_bold: bool = False,
    text_italic: bool = False,
    rotation: int = 0,
    z_index: int = 0,
) -> dict[str, Any]:
    """Create a text annotation on the lab canvas.

    Call lab_get first to get node positions. Place text relative to nodes:
    - Label above a node: x1=node_x, y1=node_y-45
    - Label below a node: x1=node_x, y1=node_y+30
    - Zone title inside a rectangle: x1=rect_x1+10, y1=rect_y1+5
    """
    lab = _get_lab(lab_id)
    a = lab.create_annotation(
        "text",
        x1=x1,
        y1=y1,
        text_content=text_content,
        color=color,
        border_color=border_color,
        text_font=text_font,
        text_size=text_size,
        text_bold=text_bold,
        text_italic=text_italic,
        rotation=rotation,
        z_index=z_index,
    )
    return {"id": a.id, "type": "text"}


@mcp.tool()
def annotation_update(
    lab_id: str,
    annotation_id: str,
    x1: int | None = None,
    y1: int | None = None,
    x2: int | None = None,
    y2: int | None = None,
    color: str | None = None,
    border_color: str | None = None,
    border_style: str | None = None,
    thickness: int | None = None,
    border_radius: int | None = None,
    rotation: int | None = None,
    text_content: str | None = None,
    text_font: str | None = None,
    text_size: int | None = None,
    text_bold: bool | None = None,
    text_italic: bool | None = None,
    line_start: str | None = None,
    line_end: str | None = None,
    z_index: int | None = None,
) -> str:
    """Update properties of an existing annotation. Only provided fields are changed.

    NOTE: For rectangles/ellipses, x2=width and y2=height (not absolute coords).
    For lines, x2/y2 are the endpoint coordinates.
    """
    lab = _get_lab(lab_id)
    a = lab.get_annotation_by_id(annotation_id)
    props = {
        "x1": x1,
        "y1": y1,
        "x2": x2,
        "y2": y2,
        "color": color,
        "border_color": border_color,
        "border_style": border_style,
        "thickness": thickness,
        "border_radius": border_radius,
        "rotation": rotation,
        "text_content": text_content,
        "text_font": text_font,
        "text_size": text_size,
        "text_bold": text_bold,
        "text_italic": text_italic,
        "line_start": line_start,
        "line_end": line_end,
        "z_index": z_index,
    }
    for key, value in props.items():
        if value is not None and hasattr(a, key):
            setattr(a, key, value)
    return f"Annotation {annotation_id} updated"


@mcp.tool()
def annotation_delete(lab_id: str, annotation_id: str) -> str:
    """Delete an annotation from a lab."""
    lab = _get_lab(lab_id)
    lab.remove_annotation(annotation_id)
    return f"Annotation {annotation_id} deleted"


@mcp.tool()
def annotation_delete_all(lab_id: str) -> str:
    """Delete all annotations from a lab."""
    lab = _get_lab(lab_id)
    lab.remove_annotations()
    return f"All annotations deleted from lab {lab_id}"


# ---------------------------------------------------------------------------
# Auto-calculated annotations (node-aware)
# ---------------------------------------------------------------------------


@mcp.tool()
def annotation_create_zone(
    lab_id: str,
    node_ids: list[str],
    label: str,
    color: str = "#E3F2FD40",
    border_color: str = "#1565C0FF",
    label_color: str | None = None,
    border_style: str = "",
    thickness: int = 2,
    border_radius: int = 10,
    padding: int = 5,
    label_size: int = 14,
    z_index: int = -1,
) -> dict[str, Any]:
    """Create a labeled rectangle zone auto-sized around the given nodes.

    Creates a rectangle annotation with a text label. Consider using
    smart_annotation_create instead — it auto-calculates a rounded polygon
    shape that follows node positions more naturally and has no coordinate
    issues. Use this tool only when you need a strict rectangle shape.

    Args:
        node_ids: List of node IDs to enclose in the zone.
        label: Text label displayed at the top-left of the zone.
        color: Fill color (hex RGBA). Use low alpha for transparency.
        border_color: Border color (hex RGBA).
        label_color: Label text color. Defaults to border_color.
        padding: Extra padding around nodes (default 5px).
    """
    lab = _get_lab(lab_id)
    nodes = [lab.get_node_by_id(nid) for nid in node_ids]
    if not nodes:
        raise ValueError("node_ids must not be empty")

    x1, y1, width, height = _node_bounds(nodes, padding)

    a = lab.create_annotation(
        "rectangle",
        x1=x1,
        y1=y1,
        x2=width,
        y2=height,
        color=color,
        border_color=border_color,
        border_style=border_style,
        thickness=thickness,
        border_radius=border_radius,
        z_index=z_index,
    )
    t = lab.create_annotation(
        "text",
        x1=x1 + 5,
        y1=y1 + 3,
        text_content=label,
        color=label_color or border_color,
        text_size=label_size,
        text_bold=True,
        z_index=z_index + 2,
    )
    return {
        "rectangle_id": a.id,
        "text_id": t.id,
        "bounds": {"x1": x1, "y1": y1, "width": width, "height": height},
    }


@mcp.tool()
def annotation_create_flow(
    lab_id: str,
    from_node_id: str,
    to_node_id: str,
    label: str = "",
    color: str = "#4CAF5080",
    thickness: int = 3,
    line_end: str = "arrow",
    line_start: str | None = None,
    border_style: str = "4,2",
    label_color: str | None = None,
    z_index: int = -2,
) -> dict[str, Any]:
    """Create a labeled flow arrow between two nodes, auto-positioned.

    Draws a dashed arrow from one node to another with an optional label.
    The label is placed OFFSET from the midpoint (perpendicular to the line)
    so it doesn't overlap nodes or interface labels at the midpoint.

    BEST PRACTICES:
    - Keep labels short (e.g. "MSDP SA", "SPT", "Shared Tree")
    - For horizontal lines, label goes above the line
    - For diagonal lines, label goes to the side
    - Use empty label "" to create arrow-only flows

    Args:
        from_node_id: Source node ID.
        to_node_id: Destination node ID.
        label: Optional text label near the midpoint.
        line_end: Arrow style at destination: "arrow", "circle", "square", or None.
        line_start: Arrow style at source (default None).
        border_style: "" (solid), "2,2" (dotted), "4,2" (dashed).
    """
    lab = _get_lab(lab_id)
    node_a = lab.get_node_by_id(from_node_id)
    node_b = lab.get_node_by_id(to_node_id)

    kwargs: dict[str, Any] = dict(
        x1=node_a.x,
        y1=node_a.y,
        x2=node_b.x,
        y2=node_b.y,
        color=color,
        border_color=color,
        border_style=border_style,
        thickness=thickness,
        z_index=z_index,
    )
    if line_end is not None:
        kwargs["line_end"] = line_end
    if line_start is not None:
        kwargs["line_start"] = line_start

    a = lab.create_annotation("line", **kwargs)
    result: dict[str, Any] = {"line_id": a.id}

    if label:
        mid_x = (node_a.x + node_b.x) // 2
        mid_y = (node_a.y + node_b.y) // 2

        # Offset label perpendicular to the line to avoid overlap
        dx = node_b.x - node_a.x
        dy = node_b.y - node_a.y
        if abs(dy) > abs(dx):
            # Mostly vertical line — place label to the right
            mid_x += 25
            mid_y -= 5
        else:
            # Mostly horizontal or diagonal — place label above
            mid_y -= 20

        t = lab.create_annotation(
            "text",
            x1=mid_x,
            y1=mid_y,
            text_content=label,
            color=label_color or color.replace("80", "FF").replace("60", "FF"),
            text_size=11,
            text_italic=True,
            z_index=z_index + 4,
        )
        result["text_id"] = t.id

    return result


@mcp.tool()
def annotation_create_node_label(
    lab_id: str,
    node_id: str,
    label: str,
    position: str = "above",
    color: str = "#D32F2FFF",
    text_size: int = 12,
    text_bold: bool = False,
    text_italic: bool = True,
    z_index: int = 2,
) -> dict[str, Any]:
    """Create a text label positioned relative to a node, auto-placed.

    Positions account for node icon, node name label, and interface labels
    rendered by CML. Use "left" or "right" to avoid overlapping interface
    labels. "above" clears the topmost interface label. "below" clears the
    node name and all interface labels below the node.

    BEST PRACTICES:
    - Prefer "left" or "right" for nodes with many interfaces
    - "above" works for nodes at the top of a zone (interfaces go down)
    - "below" works for nodes at the bottom (clear of everything)
    - Keep labels short to avoid overlapping adjacent nodes

    Args:
        node_id: The node to label.
        label: Text content.
        position: "above", "below", "left", or "right" of the node.
    """
    lab = _get_lab(lab_id)
    node = lab.get_node_by_id(node_id)

    # Count interfaces to estimate vertical space taken by interface labels
    iface_count = len(node.interfaces())
    iface_height = min(iface_count, 4) * 10

    offsets = {
        "above": (0, -20 - iface_height),
        "below": (0, 22 + iface_height),
        "left": (-70, -5),
        "right": (35, -5),
    }
    dx, dy = offsets.get(position, (0, -20 - iface_height))

    a = lab.create_annotation(
        "text",
        x1=node.x + dx,
        y1=node.y + dy,
        text_content=label,
        color=color,
        text_size=text_size,
        text_bold=text_bold,
        text_italic=text_italic,
        z_index=z_index,
    )
    return {"id": a.id, "type": "text"}


@mcp.tool()
def annotation_create_info_panel(
    lab_id: str,
    text: str,
    x: int,
    y: int,
    text_size: int = 8,
    text_color: str = "#333333FF",
    bg_color: str = "#FFFFFFCC",
    border_color: str = "#333333FF",
    border_radius: int = 6,
    padding: int = 8,
    z_index: int = -1,
) -> dict[str, Any]:
    """Create a framed multi-line text info panel.

    Places multi-line text at (x, y) with a background rectangle frame
    auto-sized to fit the text content. Frame dimensions are calculated
    from the number of lines and longest line in the text.

    Use for IP addressing tables, verification commands, configuration
    notes, or any reference info placed beside the topology.

    Supports newlines in text content for multi-line blocks.

    Args:
        text: Multi-line text content (use newlines).
        x: X position of the panel top-left corner.
        y: Y position of the panel top-left corner.
        text_size: Font size (default 8 for info panels).
        text_color: Text color.
        bg_color: Background fill color (default white semi-transparent).
        border_color: Border color.
        padding: Padding inside the frame.
    """
    lab = _get_lab(lab_id)

    lines = text.split("\n")
    max_chars = max(len(line) for line in lines)
    line_count = len(lines)

    # CML renders text in pt units with monospace font
    # Base estimates + 30% margin for CML rendering overhead
    char_width = text_size * 1.17
    line_height = text_size * 2.86
    frame_width = int(max_chars * char_width) + padding * 2
    frame_height = int(line_count * line_height) + padding * 2

    r = lab.create_annotation(
        "rectangle",
        x1=x - padding,
        y1=y - padding,
        x2=frame_width,
        y2=frame_height,
        color=bg_color,
        border_color=border_color,
        border_radius=border_radius,
        thickness=1,
        z_index=z_index,
    )
    t = lab.create_annotation(
        "text",
        x1=x,
        y1=y,
        text_content=text,
        color=text_color,
        text_size=text_size,
        z_index=z_index + 1,
    )
    return {
        "rectangle_id": r.id,
        "text_id": t.id,
        "frame": {"width": frame_width, "height": frame_height},
    }


@mcp.tool()
def annotation_create_banner(
    lab_id: str,
    text: str,
    x: int,
    y: int,
    width: int,
    height: int,
    text_size: int = 16,
    text_color: str = "#FFFFFFFF",
    bg_color: str = "#1565C0FF",
    border_color: str | None = None,
    border_radius: int = 6,
    text_bold: bool = True,
    text_italic: bool = False,
    z_index: int = 5,
) -> dict[str, Any]:
    """Create a framed text banner — text with a background rectangle.

    You must specify explicit width and height for the background frame.
    Text is placed with a small inset from the top-left corner.

    Args:
        text: The text content.
        x: X position of the banner top-left corner.
        y: Y position of the banner top-left corner.
        width: Width of the background rectangle in canvas pixels.
        height: Height of the background rectangle in canvas pixels.
        text_size: Font size (default 16).
        text_color: Text color (hex RGBA, default white).
        bg_color: Background fill color (hex RGBA, default blue).
        border_color: Border color. Defaults to bg_color.
    """
    lab = _get_lab(lab_id)

    r = lab.create_annotation(
        "rectangle",
        x1=x,
        y1=y,
        x2=width,
        y2=height,
        color=bg_color,
        border_color=border_color or bg_color,
        border_radius=border_radius,
        z_index=z_index,
    )
    t = lab.create_annotation(
        "text",
        x1=x + 4,
        y1=y + 2,
        text_content=text,
        color=text_color,
        text_size=text_size,
        text_bold=text_bold,
        text_italic=text_italic,
        z_index=z_index + 1,
    )
    return {
        "rectangle_id": r.id,
        "text_id": t.id,
        "bounds": {"x1": x, "y1": y, "width": width, "height": height},
    }


@mcp.tool()
def annotation_create_node_banner(
    lab_id: str,
    node_id: str,
    text: str,
    width: int,
    height: int,
    position: str = "above",
    text_size: int = 12,
    text_color: str = "#FFFFFFFF",
    bg_color: str = "#1565C0FF",
    border_color: str | None = None,
    border_radius: int = 4,
    z_index: int = 5,
) -> dict[str, Any]:
    """Create a framed text banner positioned relative to a node.

    You must specify explicit width and height for the background frame.
    Position is calculated relative to the node, accounting for the node
    icon, name label, and interface labels.

    Args:
        node_id: Node to attach the banner to.
        text: Banner text content.
        width: Width of the background rectangle in canvas pixels.
        height: Height of the background rectangle in canvas pixels.
        position: "above", "below", "left", or "right".
    """
    lab = _get_lab(lab_id)
    node = lab.get_node_by_id(node_id)

    iface_count = len(node.interfaces())
    iface_height = min(iface_count, 4) * 8

    offsets = {
        "above": (-width // 2, -28 - height),
        "below": (-width // 2, 18 + iface_height),
        "left": (-width - 10, -height // 2),
        "right": (30, -height // 2),
    }
    dx, dy = offsets.get(position, (-width // 2, -28 - height))

    bx = node.x + dx
    by = node.y + dy

    r = lab.create_annotation(
        "rectangle",
        x1=bx,
        y1=by,
        x2=width,
        y2=height,
        color=bg_color,
        border_color=border_color or bg_color,
        border_radius=border_radius,
        z_index=z_index,
    )
    t = lab.create_annotation(
        "text",
        x1=bx + 3,
        y1=by + 1,
        text_content=text,
        color=text_color,
        text_size=text_size,
        text_bold=True,
        z_index=z_index + 1,
    )
    return {
        "rectangle_id": r.id,
        "text_id": t.id,
        "bounds": {"x1": bx, "y1": by, "x2": bx + width, "y2": by + height},
    }


# ---------------------------------------------------------------------------
# Smart Annotations (tag-based auto-grouping)
# ---------------------------------------------------------------------------


@mcp.tool()
def smart_annotation_list(lab_id: str) -> list[dict[str, Any]]:
    """List all smart annotations in a lab."""
    lab = _get_lab(lab_id)
    return [
        {
            "id": sa.id,
            "tag": sa.tag,
            "label": sa.label,
            "is_on": sa.is_on,
            "padding": sa.padding,
            "thickness": sa.thickness,
            "fill_color": sa.fill_color,
            "border_color": sa.border_color,
            "border_style": sa.border_style,
            "z_index": sa.z_index,
        }
        for sa in lab.smart_annotations()
    ]


@mcp.tool()
def smart_annotation_create(
    lab_id: str,
    tag: str,
    node_ids: list[str],
    label: str | None = None,
    fill_color: str = "#FFFFFFFF",
    border_color: str = "#00000080",
    border_style: str = "",
    thickness: int = 1,
    padding: int = 35,
    z_index: int = 0,
) -> dict[str, Any]:
    """Create a smart annotation that auto-groups nodes by tag.

    PREFERRED over annotation_create_zone for grouping nodes. Smart
    annotations create a rounded polygon shape that follows node positions
    naturally, with auto-sizing, no coordinate bugs, and symmetric rendering.

    Nodes in node_ids will be tagged and visually grouped on the canvas.
    The shape auto-calculates from node positions — no manual coordinates.

    Properties adjustable after creation: padding, tag_size, tag_offset_x,
    tag_offset_y, group_distance, fill_color, border_color, thickness,
    border_style, is_on (visibility toggle), z_index.

    Use padding=45 for comfortable spacing around nodes with interface labels.
    """
    lab = _get_lab(lab_id)
    kwargs: dict[str, Any] = dict(
        fill_color=fill_color,
        border_color=border_color,
        border_style=border_style,
        thickness=thickness,
        padding=padding,
        z_index=z_index,
    )
    if label is not None:
        kwargs["label"] = label
    sa = lab.create_smart_annotation(tag, node_ids, **kwargs)
    return {"id": sa.id, "tag": sa.tag, "label": sa.label}


@mcp.tool()
def smart_annotation_update(
    lab_id: str,
    annotation_id: str,
    label: str | None = None,
    is_on: bool | None = None,
    fill_color: str | None = None,
    border_color: str | None = None,
    border_style: str | None = None,
    thickness: int | None = None,
    padding: int | None = None,
    z_index: int | None = None,
) -> str:
    """Update properties of a smart annotation."""
    lab = _get_lab(lab_id)
    sa = lab.get_smart_annotation_by_id(annotation_id)
    props = {
        "label": label,
        "is_on": is_on,
        "fill_color": fill_color,
        "border_color": border_color,
        "border_style": border_style,
        "thickness": thickness,
        "padding": padding,
        "z_index": z_index,
    }
    for key, value in props.items():
        if value is not None:
            setattr(sa, key, value)
    return f"Smart annotation {annotation_id} updated"


@mcp.tool()
def smart_annotation_delete(lab_id: str, annotation_id: str) -> str:
    """Delete a smart annotation from a lab."""
    lab = _get_lab(lab_id)
    lab.remove_smart_annotation(annotation_id)
    return f"Smart annotation {annotation_id} deleted"


# ---------------------------------------------------------------------------
# Lab convergence & state
# ---------------------------------------------------------------------------


@mcp.tool()
def lab_wait_converged(lab_id: str, max_iterations: int = 500) -> str:
    """Wait until all nodes in a lab have converged (booted and ready)."""
    lab = _get_lab(lab_id)
    lab.wait_until_lab_converged(max_iterations=max_iterations)
    return f"Lab {lab_id} has converged"


@mcp.tool()
def lab_find_by_title(title: str, server: str = "all") -> list[dict[str, Any]]:
    """Find labs by title (partial match).

    Args:
        server: "big", "small", or "all" (default) to search both servers.
    """
    results = []
    servers = ["big", "small"] if server == "all" else [server]
    for srv in servers:
        try:
            client = _get_client(srv)
            for lab in client.find_labs_by_title(title):
                results.append({
                    "id": lab.id,
                    "title": lab.title,
                    "state": lab.state(),
                    "server": srv,
                })
        except Exception:
            continue
    return results


# ---------------------------------------------------------------------------
# ESXi VM Management (SSH)
# ---------------------------------------------------------------------------

_ESXI_HOST = os.environ.get("ESXI_HOST", "192.168.137.101")
_ESXI_USER = os.environ.get("ESXI_USER", "root")
_ESXI_PASS = os.environ.get("ESXI_PASS", "")


def _esxi_run(command: str) -> str:
    """Run a command on ESXi via SSH."""
    import paramiko

    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    try:
        client.connect(
            _ESXI_HOST, username=_ESXI_USER, password=_ESXI_PASS, timeout=10
        )
        _, stdout, stderr = client.exec_command(command)
        output = stdout.read().decode().strip()
        error = stderr.read().decode().strip()
        return output if not error else f"{output}\nSTDERR: {error}"
    finally:
        client.close()


@mcp.tool()
def esxi_vm_list() -> str:
    """List all VMs on the ESXi host with their IDs, names, and files."""
    return _esxi_run("vim-cmd vmsvc/getallvms")


@mcp.tool()
def esxi_vm_status(vm_id: int) -> str:
    """Get the power state of a VM on ESXi.

    Args:
        vm_id: The VM ID (from esxi_vm_list).
    """
    return _esxi_run(f"vim-cmd vmsvc/power.getstate {vm_id}")


@mcp.tool()
def esxi_vm_start(vm_id: int) -> str:
    """Power on a VM on ESXi.

    Args:
        vm_id: The VM ID to power on.
    """
    return _esxi_run(f"vim-cmd vmsvc/power.on {vm_id}")


@mcp.tool()
def esxi_vm_stop(vm_id: int, graceful: bool = True) -> str:
    """Power off a VM on ESXi.

    Args:
        vm_id: The VM ID to power off.
        graceful: If True, uses guest shutdown (requires VMware Tools).
                  If False, does a hard power off.
    """
    cmd = "power.shutdown" if graceful else "power.off"
    return _esxi_run(f"vim-cmd vmsvc/{cmd} {vm_id}")


@mcp.tool()
def esxi_host_info() -> str:
    """Get ESXi host version and hardware info."""
    version = _esxi_run("esxcli system version get")
    hostname = _esxi_run("esxcli system hostname get")
    return f"{hostname}\n\n{version}"


# ---------------------------------------------------------------------------
# Cisco UCS CIMC Management (SSH)
# ---------------------------------------------------------------------------

_CIMC_HOST = os.environ.get("CIMC_HOST", "192.168.137.199")
_CIMC_USER = os.environ.get("CIMC_USER", "admin")
_CIMC_PASS = os.environ.get("CIMC_PASS", "")


def _cimc_run(commands: list[str], wait: float = 1.5) -> str:
    """Run commands on CIMC via interactive SSH shell."""
    import paramiko

    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    try:
        client.connect(
            _CIMC_HOST, username=_CIMC_USER, password=_CIMC_PASS, timeout=10
        )
        shell = client.invoke_shell()
        time.sleep(2)
        shell.recv(65535)  # clear banner

        output_parts = []
        for cmd in commands:
            shell.send(cmd + "\n")
            time.sleep(wait)
            chunk = shell.recv(65535).decode()
            output_parts.append(chunk)

        return "\n".join(output_parts).strip()
    finally:
        client.close()


@mcp.tool()
def cimc_power_status() -> str:
    """Get the current power status of the UCS server via CIMC."""
    return _cimc_run(["show chassis"])


@mcp.tool()
def cimc_power_on() -> str:
    """Power on the UCS server via CIMC."""
    return _cimc_run(["scope chassis", "power on", "y", "exit"])


@mcp.tool()
def cimc_power_off(graceful: bool = True) -> str:
    """Power off the UCS server via CIMC.

    Args:
        graceful: If True, sends ACPI shutdown. If False, hard power off.
    """
    cmd = "power shutdown" if graceful else "power off"
    return _cimc_run(["scope chassis", cmd, "y", "exit"])


@mcp.tool()
def cimc_power_cycle() -> str:
    """Power cycle the UCS server via CIMC."""
    return _cimc_run(["scope chassis", "power cycle", "y", "exit"])


@mcp.tool()
def cimc_faults() -> str:
    """Show active faults/alarms on the UCS server via CIMC."""
    return _cimc_run(["show fault"])


@mcp.tool()
def cimc_health() -> str:
    """Show hardware health: fans, PSUs, and temperatures via CIMC."""
    return _cimc_run([
        "scope chassis",
        "show fan",
        "show psu",
        "exit",
    ], wait=2)


@mcp.tool()
def cimc_run_command(commands: list[str]) -> str:
    """Run arbitrary CIMC CLI commands via SSH.

    CIMC uses scope-based navigation. Send a list of commands
    that will be executed sequentially in an interactive shell.

    Examples:
    - ["show chassis"] — server power and serial
    - ["show fault"] — active faults
    - ["scope chassis", "show fan", "exit"] — fan status
    - ["scope cimc", "show network", "exit"] — CIMC network config
    """
    return _cimc_run(commands)


# ---------------------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------------------


def main():
    transport = os.environ.get("MCP_TRANSPORT", "stdio")
    mcp.run(transport=transport)


if __name__ == "__main__":
    main()
