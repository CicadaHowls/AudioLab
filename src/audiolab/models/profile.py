from dataclasses import asdict, dataclass, field


GRAPHIC_FREQUENCIES = (31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000)


@dataclass
class PeakingBand:
    frequency: float
    gain_db: float = 0.0
    q: float = 1.0
    enabled: bool = True


@dataclass
class EqualizerProfile:
    name: str
    device_id: str
    graphic_gains: list[float] = field(default_factory=lambda: [0.0] * 10)
    parametric_bands: list[PeakingBand] = field(default_factory=list)
    preamp_db: float = 0.0
    source: str = "manual"
    notes: str = ""
    game_executable: str = ""
    apo_device_pattern: str = ""
    # Spotify auto-switch tags (Linux MPRIS): use this profile while Spotify
    # plays, optionally only for the listed artists.
    spotify_profile: bool = False
    spotify_artists: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "EqualizerProfile":
        bands = [PeakingBand(**b) for b in data.get("parametric_bands", [])]
        raw_artists = data.get("spotify_artists") or []
        if isinstance(raw_artists, str):
            raw_artists = raw_artists.split(",")
        artists = [" ".join(str(a).split()) for a in raw_artists if str(a).strip()]
        return cls(
            name=str(data["name"]), device_id=str(data["device_id"]),
            graphic_gains=[float(v) for v in data.get("graphic_gains", [0.0] * 10)],
            parametric_bands=bands, preamp_db=float(data.get("preamp_db", 0.0)),
            source=str(data.get("source", "manual")), notes=str(data.get("notes", "")),
            game_executable=str(data.get("game_executable", "")),
            apo_device_pattern=str(data.get("apo_device_pattern", "")),
            spotify_profile=bool(data.get("spotify_profile", False)),
            spotify_artists=artists,
        )


@dataclass(frozen=True)
class Headphone:
    id: str
    name: str
    connection_notes: str
    apo_device_pattern: str = "all"
    # Substrings that identify this headset's PipeWire output devices (matched
    # against the sink description and node name, case-insensitive).
    output_patterns: tuple[str, ...] = ()

    def output_matches(self, description: str, node_name: str = "") -> bool:
        haystack = f"{description} {node_name}".casefold()
        patterns = self.output_patterns or (self.name,)
        return any(pattern.casefold() in haystack for pattern in patterns)


HEADPHONES = (
    Headphone("arctis_nova_7", "SteelSeries Arctis Nova 7", "USB wireless dongle or 3.5 mm wired", "Arctis Nova 7",
              ("Arctis Nova 7",)),
    Headphone("momentum_5", "Sennheiser MOMENTUM 5 Wireless", "Bluetooth or wired connection", "MOMENTUM 5",
              ("MOMENTUM 5",)),
    Headphone("jbl_flip_6", "JBL Flip 6", "Bluetooth speaker (A2DP)", "JBL Flip 6",
              ("JBL Flip 6", "Party Pill")),
)
