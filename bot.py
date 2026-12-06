import os
import ast
import operator as op
from datetime import datetime

import aiohttp
import discord
from discord.ext import commands

# ==================== 상수 ====================
TIER_CHANNEL_KEYWORD = "korean-tier"
BLACKLIST_CHANNEL_KEYWORD = "black-list"
PLAYER_CHANNEL_KEYWORD = "한국인-플레이어"
VERIFIED_ROLE_NAME = "Verified"

# ==================== 인텐트 / 봇 ====================
intents = discord.Intents.default()
intents.message_content = True
intents.members = True

# ==================== 런타임 상태 ====================
korean_tiers: dict = {}         
tier_message_ids: dict = {}     
_bot_session = None             

CURRENT_RATE = {
    "krw": 10000,
    "robux": 1250
}

# ==================== 안전한 수학 계산기 파서 ====================
ALLOWED_OPERATORS = {
    ast.Add: op.add,
    ast.Sub: op.sub,
    ast.Mult: op.mul,
    ast.Div: op.truediv,
    ast.Pow: op.pow,
    ast.Mod: op.mod,
    ast.USub: op.neg,
}

def safe_eval(node):
    if isinstance(node, ast.Expression):
        return safe_eval(node.body)
    elif isinstance(node, ast.Constant):
        if isinstance(node.value, (int, float)):
            return node.value
        raise ValueError("숫자만 입력 가능합니다.")
    elif isinstance(node, ast.BinOp):
        if type(node.op) not in ALLOWED_OPERATORS:
            raise ValueError("지원하지 않는 연산자입니다.")
        return ALLOWED_OPERATORS[type(node.op)](safe_eval(node.left), safe_eval(node.right))
    elif isinstance(node, ast.UnaryOp):
        if type(node.op) not in ALLOWED_OPERATORS:
            raise ValueError("지원하지 않는 연산자입니다.")
        return ALLOWED_OPERATORS[type(node.op)](safe_eval(node.operand))
    else:
        raise ValueError("올바른 수식이 아닙니다.")

# ==================== API / 데이터 유틸 ====================
def _get_session() -> aiohttp.ClientSession:
    global _bot_session
    if _bot_session is None or _bot_session.closed:
        _bot_session = aiohttp.ClientSession()
    return _bot_session


async def _close_session():
    global _bot_session
    if _bot_session and not _bot_session.closed:
        await _bot_session.close()
        _bot_session = None


async def _safe_delete(msg: discord.Message, delay: float = 4.0):
    try:
        await msg.delete(delay=delay)
    except (discord.Forbidden, discord.NotFound, discord.HTTPException):
        pass


async def _safe_purge(channel: discord.TextChannel, limit: int = 10, check=None):
    try:
        return await channel.purge(limit=limit, check=check)
    except (discord.Forbidden, discord.HTTPException, AttributeError):
        return []


def _rebuild_tiers_contiguous():
    ordered = [korean_tiers[r] for r in sorted(korean_tiers.keys())]
    korean_tiers.clear()
    for idx, name in enumerate(ordered, start=1):
        korean_tiers[idx] = name


def _add_tier(rank: int, name: str):
    names = [korean_tiers[r] for r in sorted(korean_tiers.keys())]
    if rank < 1 or rank > len(names) + 1:
        return False
    names.insert(rank - 1, name)
    korean_tiers.clear()
    for idx, n in enumerate(names, start=1):
        korean_tiers[idx] = n
    return True


def _remove_tier(rank: int):
    if rank not in korean_tiers:
        return False
    names = [korean_tiers[r] for r in sorted(korean_tiers.keys())]
    names.pop(rank - 1)
    korean_tiers.clear()
    for idx, n in enumerate(names, start=1):
        korean_tiers[idx] = n
    return True


def _has_duplicate(name: str) -> bool:
    target = name.strip().lower()
    return any(v.strip().lower() == target for v in korean_tiers.values())


async def _find_channel(guild, keyword: str, fallback=None):
    if guild is None:
        return fallback
    return discord.utils.find(lambda c: keyword in c.name, guild.text_channels) or fallback


def build_tier_embed() -> discord.Embed:
    embed = discord.Embed(
        title="✨ 대한민국 데스볼 TOP PLAYERS ✨",
        color=0xFEE75C,
    )
    if not korean_tiers:
        embed.description = "현재 등록된 티어 유저가 없습니다."
        return embed

    number_emojis = {4: "4️⃣", 5: "5️⃣", 6: "6️⃣", 7: "7️⃣", 8: "8️⃣", 9: "9️⃣", 10: "🔟"}
    lines = []
    for rank in sorted(korean_tiers.keys()):
        name = korean_tiers[rank]
        if rank == 1:
            medal = "🥇"
        elif rank == 2:
            medal = "🥈"
        elif rank == 3:
            medal = "🥉"
        else:
            medal = number_emojis.get(rank, "🔹")
        lines.append(f"{medal} **{rank}위.** `{name}`")
    embed.description = "\n".join(lines)
    return embed


async def _refresh_tier_embed(guild, fallback_channel) -> None:
    target = await _find_channel(guild, TIER_CHANNEL_KEYWORD, fallback_channel)
    if target is None:
        return

    embed = build_tier_embed()
    cached_id = tier_message_ids.get(target.id)

    if cached_id:
        try:
            msg = await target.fetch_message(cached_id)
            await msg.edit(embed=embed)
            return
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            tier_message_ids.pop(target.id, None)

    def _is_tier_msg(m: discord.Message) -> bool:
        if m.author.id != bot.user.id or not m.embeds:
            return False
        title = m.embeds[0].title or ""
        return "TOP PLAYERS" in title

    await _safe_purge(target, limit=50, check=_is_tier_msg)
    try:
        msg = await target.send(embed=embed)
        tier_message_ids[target.id] = msg.id
    except (discord.Forbidden, discord.HTTPException):
        pass


def build_robux_embed() -> discord.Embed:
    embed = discord.Embed(
        title="💰 로블록스 로벅스 거래 계산기",
        description="아래 버튼을 눌러 원하는 계산을 편리하게 진행하세요!\n환율은 관리자에 의해 실시간으로 변경될 수 있습니다.",
        color=0xF1C40F
    )
    embed.add_field(
        name="📌 현재 적용 환율", 
        value=f"**{CURRENT_RATE['krw']:,}원** = **{CURRENT_RATE['robux']:,} R$**", 
        inline=False
    )
    embed.set_footer(text="💡 30% 수수료 계산기 및 일반 계산기를 지원합니다.")
    return embed

# ==================== Roblox / Rolimons API ====================
async def get_item_thumbnail(item_id: int):
    session = _get_session()
    url = (
        f"https://thumbnails.roblox.com/v1/assets?assetIds={item_id}"
        f"&returnPolicy=PlaceHolder&size=420x420&format=Png&isCircular=false"
    )
    try:
        async with session.get(url) as resp:
            if resp.status == 200:
                data = await resp.json()
                arr = data.get("data") or []
                if arr:
                    return arr[0].get("imageUrl")
    except Exception:
        pass
    return None


async def fetch_item_embed(item_id: int):
    session = _get_session()
    try:
        async with session.get("https://www.rolimons.com/itemapi/itemdetails") as resp:
            if resp.status != 200:
                return None
            data = await resp.json()
    except Exception:
        return None

    item_str = str(item_id)
    items = data.get("items") or {}
    if item_str not in items:
        return None

    item_info = items[item_str]
    if not isinstance(item_info, (list, tuple)) or len(item_info) < 7:
        return None

    try:
        item_name = item_info[0]
        rap = item_info[2] if isinstance(item_info[2], int) else 0
        value = item_info[3] if isinstance(item_info[3], int) else 0
    except Exception:
        return None

    demand_dict = {-1: "알 수 없음", 0: "끔찍함", 1: "나쁨", 2: "보통", 3: "좋음", 4: "매우 높음"}
    trend_dict = {-2: "하락세(급감)", -1: "하락세", 0: "유지", 1: "상승세", 2: "상승세(급등)"}
    demand = demand_dict.get(item_info[5], "보통")
    trend = trend_dict.get(item_info[6], "유지")

    thumbnail_url = await get_item_thumbnail(item_id)

    embed = discord.Embed(
        title=f"🏷️ [{item_name}] 시세 정보",
        description=f"`🆔` **아이템 ID:** `{item_id}`",
        color=0x2B2D31,
    )
    embed.add_field(name="✨ RAP (평균 거래가)", value=f"`{rap:,} R$`", inline=True)
    embed.add_field(name="💎 가치 (Value)", value=f"`{value:,} R$`", inline=True)
    embed.add_field(name="🔥 수요 (Demand)", value=f"`{demand}`", inline=True)
    embed.add_field(name="📈 트렌드", value=f"`{trend}`", inline=True)
    if thumbnail_url:
        embed.set_thumbnail(url=thumbnail_url)
    return embed


async def get_roblox_avatar(user_id: int, session: aiohttp.ClientSession = None):
    if session is None:
        session = _get_session()

    apis = [
        f"https://thumbnails.roblox.com/v1/users/avatar-headshot?userIds={user_id}&size=420x420&format=Png&isCircular=false",
        f"https://thumbnails.roblox.com/v1/users/avatar?userIds={user_id}&size=420x420&format=Png&isCircular=false",
    ]
    for api in apis:
        try:
            async with session.get(api) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    arr = data.get("data") or []
                    if arr and arr[0].get("imageUrl"):
                        return arr[0]["imageUrl"]
        except Exception:
            pass
    return None


async def get_roblox_user_info(username: str):
    session = _get_session()

    try:
        async with session.post(
            "https://users.roblox.com/v1/usernames/users",
            json={"usernames": [username], "excludeBannedUsers": True},
        ) as resp:
            if resp.status != 200:
                return None
            data = await resp.json()
    except Exception:
        return None

    if not data.get("data"):
        return None

    user_data = data["data"][0]
    user_id = user_data.get("id")
    name = user_data.get("name", username)
    display_name = user_data.get("displayName", name)

    created_at = "알 수 없음"
    try:
        async with session.get(f"https://users.roblox.com/v1/users/{user_id}") as resp:
            if resp.status == 200:
                detail = await resp.json()
                raw_date = detail.get("created")
                if raw_date:
                    created_at = datetime.fromisoformat(
                        raw_date.replace("Z", "+00:00")
                    ).strftime("%Y년 %m월 %d일")
    except Exception:
        pass

    past_names = []
    try:
        async with session.get(
            f"https://users.roblox.com/v1/users/{user_id}/username-history"
        ) as resp:
            if resp.status == 200:
                hist = await resp.json()
                past_names = [i.get("name") for i in hist.get("data", []) if i.get("name")]
    except Exception:
        pass

    thumb_url = await get_roblox_avatar(user_id, session)

    return {
        "user_id": user_id,
        "name": name,
        "display_name": display_name,
        "created_at": created_at,
        "past_names": past_names,
        "thumb_url": thumb_url,
    }


# ==================== 스마트 계산기 뷰 ====================
class CalcButton(discord.ui.Button):
    def __init__(self, label, style, row, value=None):
        super().__init__(label=label, style=style, row=row)
        self.value = value if value is not None else label

    async def callback(self, interaction: discord.Interaction):
        view: CalculatorView = self.view
        view.update_expression(self.value)
        await interaction.response.edit_message(embed=view.get_embed(), view=view)


class CalculatorView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=600) # 10분간 유지
        self.expression = ""
        self.result = ""

        # 1행: 괄호, 클리어, 백스페이스
        self.add_item(CalcButton("(", discord.ButtonStyle.secondary, 0))
        self.add_item(CalcButton(")", discord.ButtonStyle.secondary, 0))
        self.add_item(CalcButton("⌫", discord.ButtonStyle.primary, 0, "DEL"))
        self.add_item(CalcButton("C", discord.ButtonStyle.danger, 0, "C"))

        # 2행: 숫자 7,8,9, 나누기, 제곱
        self.add_item(CalcButton("7", discord.ButtonStyle.secondary, 1))
        self.add_item(CalcButton("8", discord.ButtonStyle.secondary, 1))
        self.add_item(CalcButton("9", discord.ButtonStyle.secondary, 1))
        self.add_item(CalcButton("÷", discord.ButtonStyle.primary, 1, "/"))
        self.add_item(CalcButton("^", discord.ButtonStyle.primary, 1, "**"))

        # 3행: 숫자 4,5,6, 곱하기, 더하기
        self.add_item(CalcButton("4", discord.ButtonStyle.secondary, 2))
        self.add_item(CalcButton("5", discord.ButtonStyle.secondary, 2))
        self.add_item(CalcButton("6", discord.ButtonStyle.secondary, 2))
        self.add_item(CalcButton("×", discord.ButtonStyle.primary, 2, "*"))
        self.add_item(CalcButton("+", discord.ButtonStyle.primary, 2))

        # 4행: 숫자 1,2,3, 빼기, 소수점
        self.add_item(CalcButton("1", discord.ButtonStyle.secondary, 3))
        self.add_item(CalcButton("2", discord.ButtonStyle.secondary, 3))
        self.add_item(CalcButton("3", discord.ButtonStyle.secondary, 3))
        self.add_item(CalcButton("-", discord.ButtonStyle.primary, 3))
        self.add_item(CalcButton(".", discord.ButtonStyle.secondary, 3))

        # 5행: 0, 00, 000, %, =(결과)
        self.add_item(CalcButton("0", discord.ButtonStyle.secondary, 4))
        self.add_item(CalcButton("00", discord.ButtonStyle.secondary, 4))
        self.add_item(CalcButton("000", discord.ButtonStyle.secondary, 4))
        self.add_item(CalcButton("%", discord.ButtonStyle.secondary, 4, "/100"))
        self.add_item(CalcButton("=", discord.ButtonStyle.success, 4))

    def update_expression(self, value):
        if value == "C":
            self.expression = ""
            self.result = ""
        elif value == "DEL":
            self.expression = self.expression[:-1]
        elif value == "=":
            if not self.expression:
                return
            try:
                parsed = ast.parse(self.expression, mode='eval')
                res = safe_eval(parsed)
                
                if isinstance(res, float) and res.is_integer():
                    res = int(res)
                elif isinstance(res, float):
                    res = round(res, 4)
                    
                self.result = str(res)
                self.expression = str(res)
            except ZeroDivisionError:
                self.result = "0으로 나눌 수 없음"
            except Exception:
                self.result = "잘못된 수식"
        else:
            self.expression += value

    def get_embed(self) -> discord.Embed:
        expr = self.expression if self.expression else "0"
        
        desc = f"```\n{expr}\n```"
        if self.result:
            desc += f"\n✨ **결과:** `{self.result}`"
            
        embed = discord.Embed(
            title="🧮 스마트 계산기",
            description=desc,
            color=0x3498DB
        )
        embed.set_footer(text="내 화면에만 보이는 계산기입니다. (10분 후 만료)")
        return embed


# ==================== 모달 ====================
class ItemModal(discord.ui.Modal, title="🔍 한정판 아이템 시세 조회"):
    item_id_input = discord.ui.TextInput(label="아이템 ID", placeholder="예: 10159600649", required=True)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            item_id = int(self.item_id_input.value.strip())
        except ValueError:
            return await interaction.response.send_message("❌ 올바른 숫자를 입력해주세요.", ephemeral=True)
        if item_id <= 0:
            return await interaction.response.send_message("❌ 1 이상의 ID를 입력해주세요.", ephemeral=True)

        await interaction.response.defer(thinking=True)
        embed = await fetch_item_embed(item_id)
        if not embed:
            await interaction.followup.send("⚠️ 존재하지 않거나 한정판이 아닌 아이템 ID입니다.", ephemeral=True)
        else:
            await interaction.followup.send(embed=embed)


class KRWToRobuxModal(discord.ui.Modal, title="💵 원화 ➡️ 로벅스 계산"):
    krw_input = discord.ui.TextInput(label="원화 금액 (KRW)", placeholder="예: 10000", required=True)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            krw = int(self.krw_input.value.strip())
        except ValueError:
            return await interaction.response.send_message("❌ 숫자를 입력해주세요.", ephemeral=True)
        if krw <= 0:
            return await interaction.response.send_message("❌ 0보다 큰 금액을 입력해주세요.", ephemeral=True)
        
        robux = int((krw / CURRENT_RATE["krw"]) * CURRENT_RATE["robux"])
        
        embed = discord.Embed(title="💱 환산 결과", color=0x57F287)
        embed.add_field(name="💵 입력 금액", value=f"`{krw:,} 원`", inline=False)
        embed.add_field(name="➡️ 환산된 로벅스", value=f"**`{robux:,} R$`**", inline=False)
        embed.set_footer(text=f"적용 환율: {CURRENT_RATE['krw']:,}원 = {CURRENT_RATE['robux']:,} R$")
        
        await interaction.response.send_message(embed=embed, ephemeral=True)


class RobuxToKRWModal(discord.ui.Modal, title="💰 로벅스 ➡️ 현금 계산"):
    robux_input = discord.ui.TextInput(label="로벅스 금액 (R$)", placeholder="예: 1250", required=True)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            robux = int(self.robux_input.value.strip())
        except ValueError:
            return await interaction.response.send_message("❌ 숫자를 입력해주세요.", ephemeral=True)
        if robux <= 0:
            return await interaction.response.send_message("❌ 0보다 큰 금액을 입력해주세요.", ephemeral=True)
        
        krw = int((robux / CURRENT_RATE["robux"]) * CURRENT_RATE["krw"])
        
        embed = discord.Embed(title="💱 역환산 결과", color=0x57F287)
        embed.add_field(name="💰 입력 로벅스", value=f"`{robux:,} R$`", inline=False)
        embed.add_field(name="➡️ 환산된 현금", value=f"**`{krw:,} 원`**", inline=False)
        embed.set_footer(text=f"적용 환율: {CURRENT_RATE['krw']:,}원 = {CURRENT_RATE['robux']:,} R$")
        
        await interaction.response.send_message(embed=embed, ephemeral=True)


class FeeCalcModal(discord.ui.Modal, title="🏷️ 30% 수수료 계산기"):
    robux_input = discord.ui.TextInput(label="총 로벅스", placeholder="예: 1000", required=True)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            amount = int(self.robux_input.value.strip())
        except ValueError:
            return await interaction.response.send_message("❌ 숫자를 입력해주세요.", ephemeral=True)
        if amount <= 0:
            return await interaction.response.send_message("❌ 0보다 큰 금액을 입력해주세요.", ephemeral=True)
        received = int(amount * 0.7)
        
        embed = discord.Embed(title="📊 수수료 정산 내역", color=0xFEE75C)
        embed.add_field(name="📦 입력 금액", value=f"`{amount:,} R$`", inline=False)
        embed.add_field(name="💸 수수료 (30%)", value=f"`{amount - received:,} R$`", inline=False)
        embed.add_field(name="✨ 실수령액 (70%)", value=f"**`{received:,} R$`**", inline=False)
        
        await interaction.response.send_message(embed=embed, ephemeral=True)


class ExchangeRateModal(discord.ui.Modal, title="⚙️ 환율 설정 (관리자 전용)"):
    krw_input = discord.ui.TextInput(label="기준 원화 (KRW)", placeholder="예: 10000", default="10000", required=True)
    robux_input = discord.ui.TextInput(label="해당 원화당 로벅스 (R$)", placeholder="예: 1250", default="1250", required=True)

    async def on_submit(self, interaction: discord.Interaction):
        if not interaction.user.guild_permissions.administrator:
            return await interaction.response.send_message("❌ 이 기능은 서버 관리자만 사용할 수 있습니다.", ephemeral=True)

        try:
            krw = int(self.krw_input.value.strip())
            robux = int(self.robux_input.value.strip())
        except ValueError:
            return await interaction.response.send_message("❌ 숫자만 입력해주세요.", ephemeral=True)
            
        if krw <= 0 or robux <= 0:
            return await interaction.response.send_message("❌ 0보다 큰 숫자를 입력해주세요.", ephemeral=True)

        CURRENT_RATE["krw"] = krw
        CURRENT_RATE["robux"] = robux

        await interaction.response.defer(ephemeral=True)

        try:
            new_embed = build_robux_embed()
            await interaction.message.edit(embed=new_embed)
        except Exception:
            pass

        await interaction.followup.send(f"✅ 환율이 성공적으로 변경되었습니다: **{krw:,}원 = {robux:,} R$**", ephemeral=True)


# --- 관리자 승인용 버튼 뷰 ---
class ApprovalView(discord.ui.View):
    def __init__(self, target_user_id: int, guild_id: int, roblox_info: dict, target_channel_id: int):
        super().__init__(timeout=None)
        self.target_user_id = target_user_id
        self.guild_id = guild_id
        self.roblox_info = roblox_info
        self.target_channel_id = target_channel_id

    @discord.ui.button(label="승인", style=discord.ButtonStyle.success, emoji="✅")
    async def approve(self, interaction: discord.Interaction, button: discord.ui.Button):
        guild = bot.get_guild(self.guild_id)
        if not guild:
            return await interaction.response.send_message("❌ 서버를 찾을 수 없습니다.", ephemeral=True)
        
        member = guild.get_member(self.target_user_id)
        if not member:
            return await interaction.response.send_message("❌ 해당 유저가 서버에 없습니다.", ephemeral=True)
            
        role = discord.utils.get(guild.roles, name=VERIFIED_ROLE_NAME)
        if not role:
            return await interaction.response.send_message(f"❌ 서버에 '{VERIFIED_ROLE_NAME}' 역할이 없습니다.", ephemeral=True)

        try:
            await member.add_roles(role, reason=f"{interaction.user} 에 의해 인증 승인됨")
        except discord.Forbidden:
            return await interaction.response.send_message("❌ 봇의 권한이 부족하여 역할을 부여할 수 없습니다.", ephemeral=True)

        past_str = ", ".join(f"`{n}`" for n in self.roblox_info["past_names"]) if self.roblox_info["past_names"] else "없음"
        embed = discord.Embed(title="✨ 새로운 플레이어 인증 완료!", color=0x57F287)
        embed.add_field(name="👤 디스코드 유저", value=f"{member.mention} (`{member}`)", inline=False)
        embed.add_field(name="🎮 로블록스 아이디", value=f"`{self.roblox_info['name']}`", inline=False)
        embed.add_field(name="📛 표시 이름", value=f"`{self.roblox_info['display_name']}`", inline=False)
        embed.add_field(name="🆔 로블록스 숫자 ID", value=f"`{self.roblox_info['user_id']}`", inline=False)
        embed.add_field(name="📅 계정 생성일", value=f"`{self.roblox_info['created_at']}`", inline=False)
        embed.add_field(name="📜 과거 사용 아이디", value=past_str, inline=False)
        if self.roblox_info["thumb_url"]:
            embed.set_thumbnail(url=self.roblox_info["thumb_url"])

        channel = guild.get_channel(self.target_channel_id)
        if channel:
            try:
                await channel.send(content=f"{member.mention} 님의 연동 정보입니다.", embed=embed)
            except discord.Forbidden:
                pass

        await interaction.response.edit_message(content=f"✅ {member.mention} 님의 인증을 승인했습니다.", embed=None, view=None)
        
        try:
            await member.send("✅ 관리자에 의해 인증이 승인되었습니다! 이제 서버를 이용하실 수 있습니다.")
        except discord.Forbidden:
            pass

    @discord.ui.button(label="거절", style=discord.ButtonStyle.danger, emoji="❌")
    async def reject(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(content="❌ 인증 요청을 거절했습니다.", embed=None, view=None)
        guild = bot.get_guild(self.guild_id)
        if guild:
            member = guild.get_member(self.target_user_id)
            if member:
                try:
                    await member.send("❌ 관리자에 의해 인증 요청이 거절되었습니다.")
                except discord.Forbidden:
                    pass


class RobloxVerifyModal(discord.ui.Modal, title="🛡️ 로블록스 계정 연동"):
    roblox_name = discord.ui.TextInput(label="로블록스 아이디", placeholder="정확한 아이디 입력", required=True)

    async def on_submit(self, interaction: discord.Interaction):
        if interaction.guild is None:
            return await interaction.response.send_message("❌ 서버(길드)에서만 사용할 수 있습니다.", ephemeral=True)

        nickname = self.roblox_name.value.strip()
        if not nickname:
            return await interaction.response.send_message("❌ 아이디를 입력해주세요.", ephemeral=True)

        await interaction.response.defer(thinking=True, ephemeral=True)
        info = await get_roblox_user_info(nickname)
        if not info:
            return await interaction.followup.send("❌ 존재하지 않는 로블록스 아이디이거나 API 오류입니다.", ephemeral=True)

        admin = interaction.guild.owner
        if not admin:
            admin = next((m for m in interaction.guild.members if m.guild_permissions.administrator and not m.bot), None)

        if not admin:
            return await interaction.followup.send("❌ 승인을 처리할 서버 관리자를 찾을 수 없습니다.", ephemeral=True)

        target_channel = await _find_channel(interaction.guild, PLAYER_CHANNEL_KEYWORD, interaction.channel)

        past_str = ", ".join(f"`{n}`" for n in info["past_names"]) if info["past_names"] else "없음"
        embed = discord.Embed(
            title="🛡️ 새로운 인증 승인 요청",
            description="아래 유저가 로블록스 인증을 요청했습니다.\n**승인**하시겠습니까?",
            color=0xFEE75C
        )
        embed.add_field(name="👤 디스코드 유저", value=f"{interaction.user.mention} (`{interaction.user}`)", inline=False)
        embed.add_field(name="🎮 로블록스 아이디", value=f"`{info['name']}`", inline=False)
        embed.add_field(name="📛 표시 이름", value=f"`{info['display_name']}`", inline=False)
        embed.add_field(name="🆔 로블록스 숫자 ID", value=f"`{info['user_id']}`", inline=False)
        embed.add_field(name="📅 계정 생성일", value=f"`{info['created_at']}`", inline=False)
        embed.add_field(name="📜 과거 사용 아이디", value=past_str, inline=False)
        if info["thumb_url"]:
            embed.set_thumbnail(url=info["thumb_url"])

        view = ApprovalView(
            target_user_id=interaction.user.id,
            guild_id=interaction.guild.id,
            roblox_info=info,
            target_channel_id=target_channel.id
        )

        try:
            await admin.send(embed=embed, view=view)
            await interaction.followup.send("✅ 관리자에게 승인 요청을 보냈습니다. 승인을 기다려주세요.", ephemeral=True)
        except discord.Forbidden:
            await interaction.followup.send("❌ 관리자에게 DM을 보낼 수 없습니다. (관리자가 DM을 차단했을 수 있습니다.)", ephemeral=True)


class ReportModal(discord.ui.Modal, title="🚨 유저 블랙리스트 신고"):
    roblox_name = discord.ui.TextInput(label="신고할 로블록스 아이디", placeholder="정확한 아이디 입력", required=True)
    report_reason = discord.ui.TextInput(
        label="신고 사유",
        placeholder="예: 사기, 핵 사용, 욕설 등",
        style=discord.TextStyle.paragraph,
        required=True,
    )

    async def on_submit(self, interaction: discord.Interaction):
        if interaction.guild is None:
            return await interaction.response.send_message("❌ 서버(길드)에서만 사용할 수 있습니다.", ephemeral=True)

        nickname = self.roblox_name.value.strip()
        reason = self.report_reason.value.strip()
        if not nickname or not reason:
            return await interaction.response.send_message("❌ 아이디와 사유를 모두 입력해주세요.", ephemeral=True)

        await interaction.response.defer(thinking=True, ephemeral=True)
        info = await get_roblox_user_info(nickname)
        if not info:
            return await interaction.followup.send("❌ 존재하지 않는 로블록스 아이디이거나 API 오류입니다.", ephemeral=True)

        try:
            past_str = ", ".join(f"`{n}`" for n in info["past_names"]) if info["past_names"] else "없음"
            embed = discord.Embed(title="🚨 데스볼 블랙리스트 등록", color=0xED4245)
            embed.add_field(name="👤 신고자", value=f"{interaction.user.mention} (`{interaction.user}`)", inline=False)
            embed.add_field(name="🎮 로블록스 아이디", value=f"`{info['name']}`", inline=False)
            embed.add_field(name="📛 표시 이름", value=f"`{info['display_name']}`", inline=False)
            embed.add_field(name="🆔 로블록스 숫자 ID", value=f"`{info['user_id']}`", inline=False)
            embed.add_field(name="📅 계정 생성일", value=f"`{info['created_at']}`", inline=False)
            embed.add_field(name="📜 과거 사용 아이디", value=past_str, inline=False)
            embed.add_field(name="📝 신고 사유", value=reason, inline=False)
            if info["thumb_url"]:
                embed.set_thumbnail(url=info["thumb_url"])

            target_channel = await _find_channel(interaction.guild, BLACKLIST_CHANNEL_KEYWORD, interaction.channel)
            await target_channel.send(embed=embed)
            await interaction.followup.send("✅ 성공적으로 블랙리스트에 신고(등록)되었습니다!", ephemeral=True)
        except (discord.Forbidden, discord.HTTPException) as e:
            await interaction.followup.send(f"❌ 처리 중 문제가 발생했습니다: `{e}`", ephemeral=True)


# ==================== 영구 뷰 ====================
class TradeCalcView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="시세 검색", style=discord.ButtonStyle.primary, emoji="🔍", custom_id="calc_search", row=0)
    async def s(self, i: discord.Interaction, b: discord.ui.Button):
        await i.response.send_modal(ItemModal())

    @discord.ui.button(label="로벅스로 계산", style=discord.ButtonStyle.success, emoji="💵", custom_id="calc_krw", row=0)
    async def k(self, i: discord.Interaction, b: discord.ui.Button):
        await i.response.send_modal(KRWToRobuxModal())

    @discord.ui.button(label="현금으로 계산", style=discord.ButtonStyle.secondary, emoji="💰", custom_id="calc_rev", row=0)
    async def r(self, i: discord.Interaction, b: discord.ui.Button):
        await i.response.send_modal(RobuxToKRWModal())

    @discord.ui.button(label="30% 수수료", style=discord.ButtonStyle.danger, emoji="🏷️", custom_id="calc_fee", row=1)
    async def f(self, i: discord.Interaction, b: discord.ui.Button):
        await i.response.send_modal(FeeCalcModal())

    @discord.ui.button(label="일반 계산기", style=discord.ButtonStyle.primary, emoji="🧮", custom_id="calc_normal", row=1)
    async def normal_calc(self, i: discord.Interaction, b: discord.ui.Button):
        view = CalculatorView()
        await i.response.send_message(embed=view.get_embed(), view=view, ephemeral=True)

    @discord.ui.button(label="환율 설정", style=discord.ButtonStyle.secondary, emoji="⚙️", custom_id="calc_rate", row=1)
    async def sr(self, i: discord.Interaction, b: discord.ui.Button):
        await i.response.send_modal(ExchangeRateModal())


class VerifyView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="로블록스 계정 연동하기", style=discord.ButtonStyle.success, emoji="🔗", custom_id="verify_btn")
    async def v(self, i: discord.Interaction, b: discord.ui.Button):
        await i.response.send_modal(RobloxVerifyModal())


class ReportView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="유저 신고하기", style=discord.ButtonStyle.danger, emoji="🚨", custom_id="report_btn")
    async def report_btn_callback(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(ReportModal())


# ==================== 봇 클래스 ====================
class TierBot(commands.Bot):
    async def setup_hook(self):
        _get_session()
        self.add_view(TradeCalcView())
        self.add_view(VerifyView())
        self.add_view(ReportView())

    async def on_ready(self):
        print(f"로그인 완료: {self.user}")

    async def close(self):
        await _close_session()
        await super().close()


bot = TierBot(command_prefix="!", intents=intents)


# ==================== 글로벌 에러 핸들러 ====================
@bot.event
async def on_command_error(ctx: commands.Context, error: Exception):
    if isinstance(error, commands.CommandNotFound):
        return

    if isinstance(error, commands.CommandOnCooldown):
        # 쿨타임 에러는 조용히 무시 (도배 방지)
        return

    if isinstance(error, commands.MissingPermissions):
        try:
            await ctx.message.delete()
        except (discord.Forbidden, discord.NotFound, discord.HTTPException):
            pass
        msg = await ctx.send("❌ 이 명령어를 실행할 권한이 없습니다.")
        return await _safe_delete(msg)

    if isinstance(error, commands.CommandInvokeError):
        error = error.original

    if isinstance(error, (commands.BadArgument, commands.MissingRequiredArgument, commands.UserInputError)):
        try:
            await ctx.message.delete()
        except (discord.Forbidden, discord.NotFound, discord.HTTPException):
            pass
        cmd = ctx.command.name if ctx.command else "명령어"
        msg = await ctx.send(f"❌ 사용법이 잘못되었습니다. `!{cmd}` 형식을 확인해주세요.")
        return await _safe_delete(msg)

    print(f"[command error] {ctx.command}: {error!r}")


# ==================== 명령어 ====================
@bot.command(name="인증")
async def cmd_verify(ctx: commands.Context):
    try:
        await ctx.message.delete()
    except (discord.Forbidden, discord.NotFound, discord.HTTPException):
        pass
    embed = discord.Embed(
        title="🛡️ 로블록스 디스코드 연동 인증",
        description="아래 버튼을 눌러 본인의 아이디를 입력하고 인증하세요!\n(관리자 승인 후 역할이 부여됩니다.)",
        color=0x57F287,
    )
    await ctx.send(embed=embed, view=VerifyView())


@bot.command(name="신고패널")
@commands.has_permissions(manage_messages=True)
async def cmd_report_panel(ctx: commands.Context):
    try:
        await ctx.message.delete()
    except (discord.Forbidden, discord.NotFound, discord.HTTPException):
        pass
    embed = discord.Embed(
        title="🚨 데스볼 블랙리스트 신고 패널",
        description=(
            "아래 버튼을 눌러 신고할 유저의 로블록스 아이디와 사유를 입력하세요.\n"
            "제출된 정보는 `#black-list` 채널에 자동으로 등록됩니다."
        ),
        color=0xED4245,
    )
    await ctx.send(embed=embed, view=ReportView())


@bot.command(name="티어등록")
@commands.has_permissions(manage_messages=True)
async def cmd_tier_add(ctx: commands.Context, rank: int = None, roblox_name: str = None):
    try:
        await ctx.message.delete()
    except (discord.Forbidden, discord.NotFound, discord.HTTPException):
        pass

    if rank is None or roblox_name is None:
        msg = await ctx.send("❌ 사용법: `!티어등록 [순위] [로블록스아이디]` (예: `!티어등록 1 orxmel`)")
        return await _safe_delete(msg)

    roblox_name = roblox_name.strip()
    if not roblox_name:
        msg = await ctx.send("❌ 로블록스 아이디를 입력해주세요.")
        return await _safe_delete(msg)

    max_rank = len(korean_tiers) + 1
    if rank < 1 or rank > max_rank:
        msg = await ctx.send(f"❌ 순위는 **1 ~ {max_rank}** 사이여야 합니다. (연속 순위 유지)")
        return await _safe_delete(msg)

    if _has_duplicate(roblox_name):
        msg = await ctx.send(f"⚠️ `{roblox_name}` 은(는) 이미 티어표에 등록되어 있습니다.")
        return await _safe_delete(msg)

    if not _add_tier(rank, roblox_name):
        msg = await ctx.send("❌ 티어 등록에 실패했습니다.")
        return await _safe_delete(msg)

    await _refresh_tier_embed(ctx.guild, ctx.channel)


@bot.command(name="티어삭제")
@commands.has_permissions(manage_messages=True)
async def cmd_tier_remove(ctx: commands.Context, rank: int = None):
    try:
        await ctx.message.delete()
    except (discord.Forbidden, discord.NotFound, discord.HTTPException):
        pass

    if rank is None:
        msg = await ctx.send("❌ 사용법: `!티어삭제 [순위숫자]` (예: `!티어삭제 1`)")
        return await _safe_delete(msg)

    if rank not in korean_tiers:
        msg = await ctx.send(f"⚠️ **{rank}위**에 등록된 유저가 없습니다. (현재 인원: {len(korean_tiers)}명)")
        return await _safe_delete(msg)

    removed_name = korean_tiers[rank]
    _remove_tier(rank)
    await _refresh_tier_embed(ctx.guild, ctx.channel)

    msg = await ctx.send(f"✅ **{rank}위** `{removed_name}` 님이 삭제되었습니다.")
    await _safe_delete(msg)


@bot.command(name="티어초기화")
@commands.has_permissions(manage_messages=True)
async def cmd_tier_clear(ctx: commands.Context):
    try:
        await ctx.message.delete()
    except (discord.Forbidden, discord.NotFound, discord.HTTPException):
        pass

    korean_tiers.clear()
    await _refresh_tier_embed(ctx.guild, ctx.channel)

    msg = await ctx.send("🧹 티어표가 초기화되었습니다.")
    await _safe_delete(msg)


# 💡 중복 방지 패널 명령어
@bot.command(name="로벅스")
@commands.cooldown(1, 3, commands.BucketType.channel) # 3초에 1번만 허용
async def cmd_robux(ctx: commands.Context):
    try:
        await ctx.message.delete()
    except (discord.Forbidden, discord.NotFound, discord.HTTPException):
        pass
    
    # 기존에 채널에 있던 로벅스 패널 찾아서 청소 (중복 방지)
    def is_robux_panel(m: discord.Message):
        return (
            m.author.id == bot.user.id 
            and m.embeds 
            and "로블록스 로벅스 거래 계산기" in (m.embeds[0].title or "")
        )
    await _safe_purge(ctx.channel, limit=10, check=is_robux_panel)
    
    embed = build_robux_embed()
    await ctx.send(embed=embed, view=TradeCalcView())


@bot.command(name="한정판")
async def cmd_limited(ctx: commands.Context, item_id: str = None):
    try:
        await ctx.message.delete()
    except (discord.Forbidden, discord.NotFound, discord.HTTPException):
        pass

    if item_id is None:
        embed = discord.Embed(
            title="🔍 한정판 시세 검색",
            description="`!한정판 [아이템ID]` 형식으로 입력하거나 아래 버튼을 누르세요.",
            color=0x3498DB,
        )
        view = discord.ui.View()
        btn = discord.ui.Button(label="시세 검색하기", style=discord.ButtonStyle.primary, emoji="🔍")

        async def btn_cb(interaction: discord.Interaction):
            await interaction.response.send_modal(ItemModal())

        btn.callback = btn_cb
        view.add_item(btn)
        await ctx.send(embed=embed, view=view)
        return

    try:
        item_id_int = int(item_id.strip())
    except (ValueError, AttributeError):
        msg = await ctx.send("❌ 아이템 ID는 숫자여야 합니다.")
        return await _safe_delete(msg)

    if item_id_int <= 0:
        msg = await ctx.send("❌ 1 이상의 ID를 입력해주세요.")
        return await _safe_delete(msg)

    embed = await fetch_item_embed(item_id_int)
    if not embed:
        msg = await ctx.send("⚠️ 존재하지 않거나 한정판이 아닌 아이템 ID입니다.")
        await _safe_delete(msg, delay=5)
    else:
        await ctx.send(embed=embed)


@bot.command(name="청소")
@commands.has_permissions(manage_messages=True)
async def cmd_clear(ctx: commands.Context, amount: int = 10):
    try:
        await ctx.message.delete()
    except (discord.Forbidden, discord.NotFound, discord.HTTPException):
        pass

    if amount < 1 or amount > 1000:
        msg = await ctx.send("❌ 청소 개수는 **1 ~ 1000** 사이여야 합니다.")
        return await _safe_delete(msg)

    deleted = await _safe_purge(ctx.channel, limit=amount)
    msg = await ctx.channel.send(f"🧹 **{len(deleted)}개**의 메시지를 청소했습니다!")
    await _safe_delete(msg, delay=3)


@bot.command(name="봇청소")
@commands.has_permissions(manage_messages=True)
async def cmd_bot_clear(ctx: commands.Context, amount: int = 20):
    try:
        await ctx.message.delete()
    except (discord.Forbidden, discord.NotFound, discord.HTTPException):
        pass

    if amount < 1 or amount > 1000:
        msg = await ctx.send("❌ 청소 개수는 **1 ~ 1000** 사이여야 합니다.")
        return await _safe_delete(msg)

    deleted = await _safe_purge(ctx.channel, limit=amount, check=lambda m: m.author == bot.user)
    msg = await ctx.channel.send(f"🧹 봇 메시지 **{len(deleted)}개**를 청소했습니다!")
    await _safe_delete(msg, delay=3)


# ==================== 실행 ====================
if __name__ == "__main__":
    token = os.getenv("TOKEN")
    if not token:
        print("Error: TOKEN 환경 변수가 설정되지 않았습니다!")
    else:
        bot.run(token)
