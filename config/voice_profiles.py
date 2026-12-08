"""Atomic embedded voice presets; custom settings remain independently editable."""

_JOINT_LOU_PATHS = (
    "assets/models/gpt-sovits/pretrained/s1v3.ckpt",
    "assets/models/gpt-sovits/weights/sovits/v3/lou_joint_v1_e2_l8.pth",
)
_GAME_LOU_PATHS = (
    "assets/models/gpt-sovits/pretrained/s1v3.ckpt",
    "assets/models/gpt-sovits/weights/sovits/v3/lou_game_joint_v2_e3_l8.pth",
)
_LOU_REFERENCE = (
    "assets/audio/reference/lou/lou_reference_32k.wav",
    "今の私たちは、心臓を共有した存在。二人で一つの命です。",
)
_RED_LOU_REFERENCE = (
    "assets/audio/reference/lou/lou_red_reference_32k.wav",
    "あなたはここにいてはいけない。なるべく早くこの狭間から去って。",
)
_LOU_SYNTHESIS = {
    "top_k": 5, "top_p": 1.0, "temperature": 1.0,
    "sample_steps": 16, "speed": 1.0,
}

VOICE_PROFILES = {
    "kurisu_v3": {
        "character_id": "kurisu",
        "paths": (
            "assets/models/gpt-sovits/weights/gpt/v3/xxx-e15.ckpt",
            "assets/models/gpt-sovits/weights/sovits/v3/xxx_e2_s174_l32.pth",
        ),
    },
    "kurisu_v2pro": {
        "paths": (
            "assets/models/gpt-sovits/weights/gpt/v2Pro/kurisu_v2pro-e15.ckpt",
            "assets/models/gpt-sovits/weights/sovits/v2Pro/kurisu_v2pro.pth",
        ),
    },
    "lou_joint_v1": {
        "paths": _JOINT_LOU_PATHS,
        "reference": _LOU_REFERENCE,
        "synthesis": _LOU_SYNTHESIS,
    },
    "lou_red_joint_v1": {
        "paths": _JOINT_LOU_PATHS,
        "reference": _RED_LOU_REFERENCE,
        "synthesis": _LOU_SYNTHESIS,
    },
    "lou_game_joint_v2": {
        "character_id": "lou-codevein2",
        "paths": _GAME_LOU_PATHS,
        "reference": _LOU_REFERENCE,
        "synthesis": _LOU_SYNTHESIS,
    },
    "lou_red_game_joint_v2": {
        "character_id": "lou-red-codevein2",
        "paths": _GAME_LOU_PATHS,
        "reference": _RED_LOU_REFERENCE,
        "synthesis": _LOU_SYNTHESIS,
    },
}


def profile_for_character(character_id: str, fallback: str) -> str:
    """Use the installed preset's explicit role binding, otherwise manual choice."""
    return next((name for name, preset in VOICE_PROFILES.items()
                 if preset.get("character_id") == character_id), fallback)


def voice_profile(profile: str) -> dict:
    selected = str(profile or "custom").strip().lower()
    if selected == "custom":
        return {}
    try:
        return VOICE_PROFILES[selected]
    except KeyError as exc:
        supported = ", ".join(("custom", *VOICE_PROFILES))
        raise ValueError(f"Unsupported TTS_VOICE_PROFILE={profile!r}; expected one of {supported}") from exc


def synthesis_parameters(profile: str) -> dict:
    return dict(voice_profile(profile).get("synthesis", {}))
