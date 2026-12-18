import base64
import binascii

import msgspec


class Config(msgspec.Struct, rename=str.upper):
    guild_id: str
    staff_team_role_id: str
    mod_role_id: str
    application_reviewer_role_id: str
    mod_log_channel_id: str
    application_panel_channel_id: str
    application_review_channel_id: str
    application_rejected_channel_id: str
    application_accepted_channel_id: str
    forum_channel_id: str
    accepted_tag_name: str
    denied_tag_name: str
    star_emoji: str
    required_stars: int

    def __post_init__(self):
        for name in self.__struct_fields__:
            value = getattr(self, name)
            if name.endswith("_id") and not (value.isascii() and value.isdigit() and int(value)):
                raise ValueError(f"Invalid {name}")
            if isinstance(value, str) and not value.strip():
                raise ValueError(f"Empty {name}")
        if self.required_stars < 1:
            raise ValueError("Invalid threshold")

    @classmethod
    def load(cls, secret):
        if not secret:
            return None
        try:
            return msgspec.json.decode(base64.b64decode(secret, validate=True), type=cls)
        except (ValueError, binascii.Error, msgspec.DecodeError):
            raise SystemExit("Invalid BSMP_CONFIG_B64 secret") from None
