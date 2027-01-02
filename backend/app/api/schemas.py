"""Response models of the larger API answers (#135).

They are the contract with the UI: `frontend/src/lib/api-schema.d.ts` is generated from the
OpenAPI schema they produce (see "API types" in CONTRIBUTING.md). Values that come from
collected attributes are typed loosely, because older scans can lack a key or hold another
type, and a response that fails validation would be an error for the user.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, PlainSerializer

# The same text as the routes without a model send (datetime.isoformat, "+00:00").
Timestamp = Annotated[datetime, PlainSerializer(lambda v: v.isoformat(), return_type=str)]


class Ref(BaseModel):
    id: int
    kind: str
    name: str


# -- entity detail ----------------------------------------------------------------------
class EntityOut(BaseModel):
    id: int
    source: str
    kind: str
    external_id: str
    name: str
    first_seen_scan: int | None
    last_seen_scan: int | None


class EntityListItem(EntityOut):
    tags: list[str]  # set by hand and from the container label


class ImpactItem(BaseModel):
    id: int
    depth: int
    via: str
    through: int
    entity: Ref


class RelatedItem(BaseModel):
    type: str
    direction: Literal["in", "out"]
    entity: Ref
    status: str | None = None  # of a monitor that watches this entry: up, down, ...


class EntityChange(BaseModel):
    id: int | None
    entity_id: int
    scan_id: int
    kind: Literal["added", "removed", "modified"]
    diff: dict[str, Any]
    scan_started_at: Timestamp


class ComposeBlock(BaseModel):
    path: str
    yaml: str


class ComposeService(BaseModel):
    project: Ref
    service: str
    blocks: list[ComposeBlock]
    reason: str | None


class Accepted(BaseModel):
    reason: str
    accepted_at: Timestamp


class Finding(BaseModel):
    severity: Literal["high", "medium", "low"]
    kind: str
    text: str
    params: dict[str, str | int | None]
    entity: Ref
    key: str  # names the hint on its entry, to accept it
    accepted: Accepted | None


class PublicHost(Ref):
    """A hostname that is reachable from the internet."""

    via: str | None  # cloudflare_tunnel
    tunnel: str | None
    status: str | None  # healthy, degraded, down or inactive
    login_required: bool  # the tunnel refuses requests without a login at Cloudflare Access
    rules_unknown: bool  # the tunnel's rules are in a file Cloudflare cannot tell Labdex about
    addresses: list[str]  # where the tunnel sends requests
    unmatched: list[str]  # those of them that Labdex has no entry for
    reaches: list[Ref]


class ImageUpdate(BaseModel):
    image: str
    newer: str | None  # tag with the same major version
    newer_major: str | None
    rebuilt: bool  # the tag points to a newer build than the one that runs
    checked_at: Timestamp | None
    reason: str | None  # why the answer is missing or old


class EntityDetail(BaseModel):
    entity: EntityOut
    impact: list[ImpactItem]
    attributes: dict[str, Any]
    related: list[RelatedItem]
    compose_service: ComposeService | None
    note: str
    tags: list[str]  # set by hand
    label_tags: list[str]  # from the container label `labdex.tags`
    changes: list[EntityChange]
    findings: list[Finding]
    public: list[PublicHost]  # the public hostnames that lead here
    update: ImageUpdate | None  # None: not a container, or its image is not looked up
    has_runbook: bool  # it is a host of its own, see GET /api/runbooks/{id}


# -- devices entered by hand -------------------------------------------------------------
class DeviceRelation(BaseModel):
    id: int
    type: str
    direction: Literal["in", "out"]  # out: the device needs the entry
    entity: Ref


class DeviceOut(BaseModel):
    id: int
    name: str
    device_type: str
    ips: list[str]
    links: list[str]
    relations: list[DeviceRelation]


# -- runbook ----------------------------------------------------------------------------
class Gaps(BaseModel):
    """Open tasks of a runbook by what is missing to rebuild the host."""

    files: int  # Compose or unit files Labdex could not read
    backup: int  # a VM or LXC without a known backup
    secrets: int  # to store in a password manager
    other: int


class RunbookSummary(Ref):
    open_tasks: int
    gaps: Gaps
    steps: int
    incomplete: bool  # the scan could not read every source, so more can be missing
    kept: bool  # from an earlier scan, because the latest could not read the host's source


class RebuildStep(Ref):
    """A host or Proxmox node in the order to rebuild all of them."""

    roles: list[Literal["node", "dns", "proxy"]]
    needs: list[Ref]  # earlier in the order: what it depends on, or its DNS server and proxy
    runbook: bool  # a node has none, unless it is also read over SSH


class GuestDisk(BaseModel):
    model_config = ConfigDict(extra="allow")

    key: str
    storage: str | None = None
    volume: str | None = None
    size_gb: float | None = None
    mount: str | None = None
    bind: bool = False
    value: str = ""


class BackupJob(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str | int | None = None
    schedule: str | None = None
    storage: str | None = None
    mode: str | None = None
    enabled: bool = False  # as has_active_backup reads a job without the flag
    pool: str | None = None
    certain: bool = False


class Snapshot(BaseModel):
    model_config = ConfigDict(extra="allow")

    name: str
    time: int | None = None
    description: str | None = None


class GuestBackup(BaseModel):
    """A backup group on a Proxmox Backup Server."""

    model_config = ConfigDict(extra="allow")

    name: str
    datastore: str
    source: str
    namespace: str = ""
    comment: str | None = None
    last_backup_on: str | None = None
    verify_state: str | None = None
    restore_on: str | None = None
    backup_count: int | None = None
    backup_bytes: int | None = None
    encrypted: bool = False
    retention: str | None = None


class RestorePlan(BaseModel):
    command: str
    datastore: str
    namespace: str
    backup_on: str
    encrypted: bool


class BackupServerState(BaseModel):
    backups: list[GuestBackup]
    incomplete: bool  # something could not be read or matched
    restore: RestorePlan | None


class NeededStorage(BaseModel):
    model_config = ConfigDict(extra="allow")

    name: str
    kind: str | None = None
    location: str | None = None
    content: str | None = None


class NeededBridge(BaseModel):
    model_config = ConfigDict(extra="allow")

    name: str
    addresses: list[str] = []
    attached_to: str | None = None
    vlan_aware: bool = False
    comment: str | None = None


class GuestNeeds(BaseModel):
    """What the Proxmox node must have before the guest can be recreated."""

    model_config = ConfigDict(extra="allow")

    storages: list[NeededStorage] = []
    bridges: list[NeededBridge] = []
    unreadable: list[str] = []


class Guest(BaseModel):
    """How to recreate a Proxmox VM or LXC; stored attributes of older scans may lack parts."""

    model_config = ConfigDict(extra="allow")

    vmid: str
    command: str
    settings: dict[str, Any] = {}
    disks: list[GuestDisk] = []
    network: dict[str, Any] = {}
    passthrough: dict[str, Any] = {}
    cloud_init: dict[str, Any] = {}
    notes: str | None = None
    backup_jobs: list[BackupJob] | None  # None: could not be read
    snapshots: list[Snapshot]
    pbs: BackupServerState | None = None  # None: no backup server in the scan
    needs: GuestNeeds = GuestNeeds()


class StepFile(BaseModel):
    model_config = ConfigDict(extra="allow")

    path: str | None = None
    content: str | None = None
    error: str | None = None


class ComposeStep(BaseModel):
    type: Literal["compose"]
    id: int
    name: str
    working_dir: str | None
    files: list[StepFile]
    containers: list[str]
    command: str


class ServiceStep(BaseModel):
    type: Literal["service"]
    id: int
    name: str
    unit: str | None
    files: list[StepFile]
    command: str


class BackupItem(BaseModel):
    container: str
    type: Literal["bind", "volume"]
    source: str | None
    target: str | None
    read_only: bool


class RouteItem(BaseModel):
    domain: str
    target: str
    proxy: str | None
    upstreams: list[str | None]


class RunbookTask(BaseModel):
    key: str
    kind: str
    params: dict[str, str | int | None]  # None: e.g. a Compose file without a path
    text: str
    custom: bool
    done: bool


class RunbookImpact(Ref):
    depth: int


class DnsTable(BaseModel):
    key: str
    rows: list[dict[str, Any]]


class DnsRestore(BaseModel):
    """What to enter again on a DNS server that runs on this host."""

    id: int
    name: str
    product: str | None = None
    tables: list[DnsTable]
    custom_rules: str | None = None
    unreadable: list[str] = []


class NeededDevice(BaseModel):
    """A device entered by hand that the host needs, such as its switch or UPS."""

    name: str
    device_type: str
    ips: list[str]
    links: list[str]
    needed_by: str  # the host itself, or what stands between it and the device


class KeptFrom(BaseModel):
    scan_id: int
    started_at: str
    failed: list[str]  # the sources the latest scan could not read
    stale: bool


class RunbookNote(Ref):
    markdown: str


class DatabaseDump(BaseModel):
    container: str
    engine: str
    dump: str
    restore: str


class EmergencyNotes(BaseModel):
    markdown: str


class HostPlace(BaseModel):
    """What puts the host at its place in the rebuild order."""

    roles: list[Literal["node", "dns", "proxy"]]
    needs: list[Ref]
    uses: list[Ref]  # its DNS server and reverse proxy


class Runbook(BaseModel):
    host: Ref
    scan_id: int | None
    incomplete: bool
    scan_errors: list[str]
    place: HostPlace | None = None  # None: kept by a version without the rebuild order
    kept_from: KeptFrom | None = None  # None: built from the latest scan
    machine: dict[str, Any]
    guest: Guest | None
    packages: list[str]
    steps: list[ComposeStep | ServiceStep]
    dns_servers: list[DnsRestore] = []  # runbooks kept from an older version have none
    devices: list[NeededDevice] = []
    backup: list[BackupItem]
    routes: list[RouteItem]
    tasks: list[RunbookTask]
    impact: list[RunbookImpact]
    notes: list[RunbookNote] = []
    databases: list[DatabaseDump] = []


# -- network ----------------------------------------------------------------------------
class NamedBy(Ref):
    via: Literal["dns", "dhcp"]


class AddressItem(BaseModel):
    ip: str
    used_by: list[Ref]
    named_by: list[NamedBy]
    conflict: bool


class PortOwner(Ref):
    process: str | None  # the listening process on a Linux host; None for a container


class PortItem(BaseModel):
    address: str
    port: int
    proto: str
    by: PortOwner
    conflict: bool


class MachinePorts(BaseModel):
    machine: Ref
    ports: list[PortItem]


class IpConflict(BaseModel):
    type: Literal["ip"]
    ip: str
    entities: list[Ref]


class PortConflict(BaseModel):
    type: Literal["port"]
    port: int
    proto: str
    machine: Ref
    entities: list[PortOwner]


class NetworkInfo(BaseModel):
    addresses: list[AddressItem]
    ports: list[MachinePorts]
    conflicts: list[IpConflict | PortConflict]
    tags: dict[int, list[str]]  # by entity id, only entries that have some
    incomplete: bool
    errors: list[str]


# -- image updates ------------------------------------------------------------------------
class ContainerUpdate(ImageUpdate):
    entity: Ref
    host: Ref | None


class ImageUpdates(BaseModel):
    enabled: bool  # for at least one source
    checking: bool  # the registries are being asked right now
    checked_at: Timestamp | None
    containers: list[ContainerUpdate]


# -- sources ----------------------------------------------------------------------------
class SourceStatus(BaseModel):
    name: str
    type: str
    enabled: bool
    state: Literal["ok", "error", "unknown", "disabled"]
    last_success: Timestamp | None
    entities: int
    error: str | None
    error_scan: int | None  # the scan the error comes from
    hint: str | None


class SourceTestOk(BaseModel):
    ok: Literal[True]
    entities: int
    relations: int
    kinds: dict[str, int]
    seconds: float


class SourceTestFailed(BaseModel):
    ok: Literal[False]
    error: str
    hint: str | None
    seconds: float


SourceTest = SourceTestOk | SourceTestFailed


# -- API tokens ---------------------------------------------------------------------------
class ApiTokenOut(BaseModel):
    id: int
    name: str
    created_at: Timestamp
    last_used_at: Timestamp | None


class ApiTokens(BaseModel):
    env: bool  # LABDEX_API_TOKEN is set
    tokens: list[ApiTokenOut]


class NewApiToken(ApiTokenOut):
    token: str  # shown once


# -- backup -------------------------------------------------------------------------------
class RestoreResult(BaseModel):
    scans: int
    notes: int
    previous: str  # where the replaced database was kept
