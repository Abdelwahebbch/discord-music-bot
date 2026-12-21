"""The welcome card image (moved from the old welcome cog)."""
import io
import os

import discord
from PIL import Image, ImageDraw, ImageFont, ImageOps

BACKGROUND_PATH = "/app/background.png"
FONT_PATH = "/app/font.ttf"


async def generate_welcome_card(member: discord.Member) -> discord.File:
    if os.path.exists(BACKGROUND_PATH):
        background = Image.open(BACKGROUND_PATH).convert("RGBA").resize((800, 300))
    else:
        background = Image.new("RGBA", (800, 300), color=(24, 25, 28, 255))

    draw = ImageDraw.Draw(background)
    avatar_bytes = await member.display_avatar.with_size(256).read()
    avatar_img = Image.open(io.BytesIO(avatar_bytes)).convert("RGBA")
    avatar_size = (140, 140)
    avatar_img = avatar_img.resize(avatar_size)

    # Circular avatar
    mask = Image.new("L", avatar_size, 0)
    ImageDraw.Draw(mask).ellipse((0, 0, avatar_size[0], avatar_size[1]), fill=255)
    circular_avatar = ImageOps.fit(avatar_img, avatar_size, centering=(0.5, 0.5))
    circular_avatar.putalpha(mask)

    # Accent ring, then the avatar
    avatar_pos = (50, 80)
    draw.ellipse(
        [avatar_pos[0] - 5, avatar_pos[1] - 5, avatar_pos[0] + avatar_size[0] + 5, avatar_pos[1] + avatar_size[1] + 5],
        outline=(88, 101, 242, 255),  # Discord Blurple
        width=5,
    )
    background.paste(circular_avatar, avatar_pos, circular_avatar)

    if os.path.exists(FONT_PATH):
        font_title = ImageFont.truetype(FONT_PATH, 42)
        font_subtitle = ImageFont.truetype(FONT_PATH, 26)
    else:
        font_title = ImageFont.load_default()
        font_subtitle = ImageFont.load_default()

    draw.text((220, 95), f"WELCOME, {member.name}!", fill=(255, 255, 255), font=font_title)
    draw.text((220, 155), f"Member #{member.guild.member_count}", fill=(180, 190, 205), font=font_subtitle)

    buffer = io.BytesIO()
    background.save(buffer, format="PNG")
    buffer.seek(0)
    return discord.File(buffer, filename="welcome_card.png")
