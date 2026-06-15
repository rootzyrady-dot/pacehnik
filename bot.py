import discord
from discord.ext import commands
from discord import app_commands
import sqlite3
import random
import asyncio
from datetime import datetime, timedelta
from collections import deque

# ---------- НАСТРОЙКИ ----------
TOKEN = "MTUxNjAzOTYwMzUyMDUzNjY0Ng.G3aJZP._yXqkF-Cr0zWxPdTbXQZ0mILKwExLVInn-8dMo"
GUILD_ID = 1427759071276171276  # ID твоего сервера
CHANNEL_ID = 1516040989192486922  # ID канала "вжвжвж"
ROLE_NAME = "пчелка"
ADMIN_ROLE_NAME = "пасечник"  # Админская роль

# Лимиты
MAX_EVENTS_PER_HOUR = 3
MAX_EVENTS_PER_NIGHT = 2
MIN_INTERVAL_MINUTES = 5
MAX_INTERVAL_HOURS = 6

# Ночное время
NIGHT_START_HOUR = 0
NIGHT_END_HOUR = 6

intents = discord.Intents.default()
intents.message_content = True
intents.members = True
intents.bans = True

# ---------- БАЗА ДАННЫХ ----------
conn = sqlite3.connect("pasechnik.db")
c = conn.cursor()
c.execute("""
    CREATE TABLE IF NOT EXISTS bee_users (
        user_id INTEGER PRIMARY KEY,
        lives INTEGER DEFAULT 10,
        honey INTEGER DEFAULT 0
    )
""")
c.execute("""
    CREATE TABLE IF NOT EXISTS shields (
        user_id INTEGER PRIMARY KEY,
        amount INTEGER DEFAULT 0
    )
""")
c.execute("""
    CREATE TABLE IF NOT EXISTS night_stats (
        id INTEGER PRIMARY KEY,
        night_date TEXT,
        events_count INTEGER DEFAULT 0
    )
""")
conn.commit()

event_times = deque(maxlen=MAX_EVENTS_PER_HOUR)
night_events_count = 0
current_night_date = ""

def get_user(user_id):
    c.execute("SELECT lives, honey FROM bee_users WHERE user_id = ?", (user_id,))
    data = c.fetchone()
    if not data:
        c.execute("INSERT INTO bee_users (user_id, lives, honey) VALUES (?, 10, 0)", (user_id,))
        conn.commit()
        return 10, 0
    return data

def update_user(user_id, lives=None, honey=None):
    if lives is not None:
        c.execute("UPDATE bee_users SET lives = ? WHERE user_id = ?", (lives, user_id))
    if honey is not None:
        c.execute("UPDATE bee_users SET honey = ? WHERE user_id = ?", (honey, user_id))
    conn.commit()

def get_shield(user_id):
    c.execute("SELECT amount FROM shields WHERE user_id = ?", (user_id,))
    data = c.fetchone()
    return data[0] if data else 0

def add_shield(user_id, amount):
    current = get_shield(user_id)
    if current > 0:
        c.execute("UPDATE shields SET amount = ? WHERE user_id = ?", (current + amount, user_id))
    else:
        c.execute("INSERT INTO shields (user_id, amount) VALUES (?, ?)", (user_id, amount))
    conn.commit()

def remove_shield(user_id):
    current = get_shield(user_id)
    if current > 1:
        c.execute("UPDATE shields SET amount = ? WHERE user_id = ?", (current - 1, user_id))
    else:
        c.execute("DELETE FROM shields WHERE user_id = ?", (user_id,))
    conn.commit()

def reset_night_counter():
    global night_events_count, current_night_date
    today = datetime.now().strftime("%Y-%m-%d")
    if current_night_date != today:
        night_events_count = 0
        current_night_date = today
        week_ago = (datetime.now() - timedelta(days=7)).strftime("%Y-%m-%d")
        c.execute("DELETE FROM night_stats WHERE night_date < ?", (week_ago,))
        conn.commit()

def is_night_time():
    now = datetime.now()
    return NIGHT_START_HOUR <= now.hour < NIGHT_END_HOUR

def can_send_night_event():
    if not is_night_time():
        return True
    reset_night_counter()
    return night_events_count < MAX_EVENTS_PER_NIGHT

def can_send_event():
    now = datetime.now()
    while event_times and event_times[0] < now - timedelta(hours=1):
        event_times.popleft()
    
    if len(event_times) >= MAX_EVENTS_PER_HOUR:
        return False
    
    return can_send_night_event()

def record_event():
    global night_events_count
    event_times.append(datetime.now())
    
    if is_night_time():
        night_events_count += 1
        c.execute("""
            INSERT OR REPLACE INTO night_stats (id, night_date, events_count) 
            VALUES (1, ?, ?)
        """, (current_night_date, night_events_count))
        conn.commit()

def get_next_interval():
    return random.randint(MIN_INTERVAL_MINUTES * 60, MAX_INTERVAL_HOURS * 3600)

def is_admin(user):
    role = discord.utils.get(user.guild.roles, name=ADMIN_ROLE_NAME)
    return role in user.roles if role else False

async def ban_user(user, guild, reason="Жизни пчёлки кончились"):
    try:
        await guild.ban(user, reason=reason, delete_message_days=0)
        return True
    except discord.Forbidden:
        print(f"❌ Нет прав для бана {user.name}")
        return False
    except Exception as e:
        print(f"❌ Ошибка при бане: {e}")
        return False

# ---------- КНОПКИ ДЛЯ ИВЕНТА ----------
class EventButtons(discord.ui.View):
    def __init__(self, event_data, bee_role):
        super().__init__(timeout=45)
        self.event_data = event_data
        self.responded_users = set()
        self.event_name = event_data.get("name", "")
        self.bee_role = bee_role
    
    @discord.ui.button(label="🏃‍♂️ УБЕЖАТЬ", style=discord.ButtonStyle.secondary, emoji="🏃")
    async def run_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.handle_action(interaction, "run", success_chance=90, honey_reward=0)
    
    @discord.ui.button(label="🛡️ ЗАЩИТИТЬСЯ", style=discord.ButtonStyle.primary, emoji="🛡️")
    async def defend_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.handle_action(interaction, "defend", success_chance=50, honey_reward=1)
    
    @discord.ui.button(label="⚔️ АТАКОВАТЬ", style=discord.ButtonStyle.danger, emoji="⚔️")
    async def attack_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.handle_action(interaction, "attack", success_chance=5, honey_reward=10)
    
    async def handle_action(self, interaction, action_type, success_chance, honey_reward):
        user = interaction.user
        
        if not self.bee_role or self.bee_role not in user.roles:
            await interaction.response.send_message("🚫 Ты не пчёлка! Получи роль `пчелка`.", ephemeral=True)
            return
        
        if user.id in self.responded_users:
            await interaction.response.send_message("🐝 Ты уже участвовал в этом событии!", ephemeral=True)
            return
        
        self.responded_users.add(user.id)
        
        special_keywords = ["торнадо", "пожар", "град", "Торнадо", "Пожар", "Град", "Лесной пожар", "Сильный град"]
        is_special_attack = action_type == "attack" and any(keyword in self.event_name.lower() for keyword in ["торнадо", "пожар", "град"])
        
        if is_special_attack:
            lives, honey = get_user(user.id)
            shield_amount = get_shield(user.id)
            
            damage = 2
            
            if shield_amount >= 2:
                remove_shield(user.id)
                remove_shield(user.id)
                await interaction.response.send_message(
                    f"🤦 **Ты че даун?** Как ты хочешь атаковать {self.event_name}?\n"
                    f"У тебя было 2 щита! Они оба сгорели, но жизни сохранены.\n"
                    f"❤️ Жизней осталось: {lives}",
                    ephemeral=True
                )
                return
            elif shield_amount == 1:
                remove_shield(user.id)
                new_lives = lives - 1
                update_user(user.id, lives=new_lives, honey=honey)
                await interaction.response.send_message(
                    f"🤦 **Ты че даун?** Как ты хочешь атаковать {self.event_name}?\n"
                    f"Щит спас тебя от одной потери жизни, но ты всё равно пострадал!\n"
                    f"❤️ -1 жизнь! Осталось: {new_lives}",
                    ephemeral=True
                )
                return
            else:
                new_lives = lives - damage
                update_user(user.id, lives=new_lives, honey=honey)
                
                if new_lives <= 0:
                    success = await ban_user(user, interaction.guild, "Идиотизм убил пчёлку")
                    if success:
                        await interaction.response.send_message(
                            f"🤦 **Ты че даун?** Как ты хочешь атаковать {self.event_name}?\n"
                            f"Твоя глупость стоила тебе {damage} жизней! Ты изгнан с пасеки!",
                            ephemeral=True
                        )
                    else:
                        await interaction.response.send_message(
                            f"🤦 **Ты че даун?** Как ты хочешь атаковать {self.event_name}?\n"
                            f"Твоя глупость стоила тебе {damage} жизней!\n"
                            f"❤️ Осталось жизней: {new_lives}",
                            ephemeral=True
                        )
                else:
                    await interaction.response.send_message(
                        f"🤦 **Ты че даун?** Как ты хочешь атаковать {self.event_name}?\n"
                        f"Твоя глупость стоила тебе {damage} жизней!\n"
                        f"❤️ Осталось жизней: {new_lives}",
                        ephemeral=True
                    )
                return
        
        roll = random.randint(1, 100)
        is_success = roll <= success_chance
        
        lives, honey = get_user(user.id)
        
        action_names = {
            "run": "убежать",
            "defend": "защититься",
            "attack": "атаковать"
        }
        
        if is_success:
            if honey_reward > 0:
                update_user(user.id, honey=honey + honey_reward)
                await interaction.response.send_message(
                    f"✅ **Успех!** Ты решил {action_names[action_type]} и преуспел!\n"
                    f"Ты получил +{honey_reward} мёда!\n"
                    f"🍯 Теперь у тебя {honey + honey_reward} мёда.\n"
                    f"❤️ Жизней осталось: {lives}",
                    ephemeral=True
                )
            else:
                await interaction.response.send_message(
                    f"✅ **Успех!** Ты решил {action_names[action_type]} и тебе удалось спастись!\n"
                    f"❤️ Жизней осталось: {lives}\n"
                    f"🍯 Мёда: {honey}",
                    ephemeral=True
                )
        else:
            shield_amount = get_shield(user.id)
            if shield_amount > 0:
                remove_shield(user.id)
                await interaction.response.send_message(
                    f"🛡️ **Защита сработала!**\n"
                    f"Ты решил {action_names[action_type]}, но потерпел неудачу.\n"
                    f"Щит спас тебя! Жизнь не снята.\n"
                    f"❤️ Жизней осталось: {lives}",
                    ephemeral=True
                )
            else:
                new_lives = lives - 1
                update_user(user.id, lives=new_lives, honey=honey)
                
                if new_lives <= 0:
                    success = await ban_user(user, interaction.guild, "Жизни пчёлки кончились")
                    if success:
                        await interaction.response.send_message(
                            f"💀 **Трагический провал!**\n"
                            f"Ты решил {action_names[action_type]}, но это была твоя последняя неудача!\n"
                            f"Ты изгнан с пасеки!",
                            ephemeral=True
                        )
                    else:
                        await interaction.response.send_message(
                            f"❌ **Провал!** Ты решил {action_names[action_type]}, но потерпел неудачу!\n"
                            f"❤️ Осталось жизней: {new_lives}",
                            ephemeral=True
                        )
                else:
                    await interaction.response.send_message(
                        f"❌ **Провал!** Ты решил {action_names[action_type]}, но потерпел неудачу!\n"
                        f"❤️ Осталось жизней: {new_lives}",
                        ephemeral=True
                    )

# ---------- БОТ ----------
class BeeClient(commands.Bot):
    def __init__(self):
        super().__init__(command_prefix="!", intents=intents)
    
    async def setup_hook(self):
        await self.tree.sync()
        print("✅ Слеш-команды синхронизированы")

bot = BeeClient()

# ---------- СЛЕШ-КОМАНДЫ ----------
@bot.tree.command(name="help", description="Показать все команды пасечника")
async def slash_help(interaction: discord.Interaction):
    embed = discord.Embed(
        title="🐝 **Веселый пасечник - помощь**",
        description="Все команды для пчёлок",
        color=discord.Color.gold()
    )
    embed.add_field(
        name="📋 Команды",
        value="`/help` - показать эту справку\n"
              "`/profile` - посмотреть свои жизни и мёд\n"
              "`/shop` - открыть магазин пасечника\n"
              "`/buy` - купить предмет (life/shield)\n"
              "`/top` - топ пчёлок по мёду\n"
              "`/addlives` - **СНЯТЬ 2 ЖИЗНИ** (рискованная команда!)",
        inline=False
    )
    embed.add_field(
        name="🎮 Механика событий",
        value="**🏃‍♂️ УБЕЖАТЬ** - 90% успех, 0 мёда\n"
              "**🛡️ ЗАЩИТИТЬСЯ** - 50% успех, +1 мёд\n"
              "**⚔️ АТАКОВАТЬ** - 5% успех, +10 мёда\n\n"
              "⚠️ **Особое правило:** Атака на природное явление (торнадо, пожар, град) = -2 жизни!\n"
              "⚠️ **Игнорирование события = -1 жизнь!**\n"
              "⚠️ **При 0 жизней - бан на сервере!**",
        inline=False
    )
    embed.add_field(
        name="🌙 Ночной режим",
        value=f"С {NIGHT_START_HOUR}:00 до {NIGHT_END_HOUR}:00 максимум {MAX_EVENTS_PER_NIGHT} ивента за всю ночь",
        inline=False
    )
    embed.add_field(
        name="🍯 О мёде",
        value="Мёд можно тратить в магазине",
        inline=False
    )
    embed.add_field(
        name="❤️ О жизнях",
        value="У каждой пчёлки 10 жизней\nЗа провал в событии -1 жизнь\nПри 0 жизней - бан на сервере",
        inline=False
    )
    embed.add_field(
        name="🛡️ Защита",
        value="Защищает от 1 неудачи (не снимает жизнь)\nКупить в магазине: 10 мёда",
        inline=False
    )
    embed.set_footer(text="Удачных событий! 🐝")
    await interaction.response.send_message(embed=embed, ephemeral=True)

@bot.tree.command(name="profile", description="Показать твой профиль пчёлки")
async def slash_profile(interaction: discord.Interaction):
    role = discord.utils.get(interaction.guild.roles, name=ROLE_NAME)
    if not role or role not in interaction.user.roles:
        await interaction.response.send_message("🚫 Ты не пчёлка! Получи роль `пчелка`.", ephemeral=True)
        return
    
    lives, honey = get_user(interaction.user.id)
    shield = get_shield(interaction.user.id)
    
    embed = discord.Embed(
        title=f"🐝 Профиль {interaction.user.display_name}",
        color=discord.Color.gold()
    )
    embed.add_field(name="❤️ Жизни", value=f"{lives}/10", inline=True)
    embed.add_field(name="🍯 Мёд", value=f"{honey}", inline=True)
    embed.add_field(name="🛡️ Защита", value=f"{shield} шт.", inline=True)
    embed.set_thumbnail(url=interaction.user.avatar.url if interaction.user.avatar else None)
    
    if lives <= 0:
        embed.add_field(name="⚠️ СТАТУС", value="Ты изгнан с пасеки!", inline=False)
    
    await interaction.response.send_message(embed=embed, ephemeral=True)

@bot.tree.command(name="shop", description="Открыть магазин пасечника")
async def slash_shop(interaction: discord.Interaction):
    role = discord.utils.get(interaction.guild.roles, name=ROLE_NAME)
    if not role or role not in interaction.user.roles:
        await interaction.response.send_message("🚫 Только для пчёлок!", ephemeral=True)
        return
    
    embed = discord.Embed(
        title="🏪 **Магазин пасечника**",
        description="Купи товары за мёд!",
        color=discord.Color.green()
    )
    embed.add_field(name="🍯 Жизнь", value="Восстановить 1 жизнь — **5 мёда**\n`/buy life`", inline=False)
    embed.add_field(name="🛡️ Защита", value="Защита от 1 штрафа — **10 мёда**\n`/buy shield`", inline=False)
    await interaction.response.send_message(embed=embed, ephemeral=True)

@bot.tree.command(name="buy", description="Купить предмет в магазине")
@app_commands.describe(item="Что купить: life, shield")
async def slash_buy(interaction: discord.Interaction, item: str):
    role = discord.utils.get(interaction.guild.roles, name=ROLE_NAME)
    if not role or role not in interaction.user.roles:
        await interaction.response.send_message("🚫 Только для пчёлок!", ephemeral=True)
        return
    
    lives, honey = get_user(interaction.user.id)
    
    if lives <= 0:
        await interaction.response.send_message("💀 Ты изгнан с пасеки и не можешь ничего купить!", ephemeral=True)
        return
    
    item = item.lower()
    
    if item == "life":
        if honey >= 5:
            update_user(interaction.user.id, lives=lives + 1, honey=honey - 5)
            await interaction.response.send_message(
                f"✅ Ты купил 1 жизнь!\n❤️ Теперь жизней: {lives + 1}\n🍯 Осталось мёда: {honey - 5}",
                ephemeral=True
            )
        else:
            await interaction.response.send_message(f"❌ Не хватает мёда! Нужно 5, у тебя {honey}", ephemeral=True)
    
    elif item in ["shield", "защита"]:
        if honey >= 10:
            add_shield(interaction.user.id, 1)
            update_user(interaction.user.id, honey=honey - 10)
            await interaction.response.send_message(
                f"🛡️ Ты купил защиту!\nТеперь у тебя {get_shield(interaction.user.id)} защит\n🍯 Осталось мёда: {honey - 10}",
                ephemeral=True
            )
        else:
            await interaction.response.send_message(f"❌ Нужно 10 мёда, у тебя {honey}", ephemeral=True)
    
    else:
        await interaction.response.send_message(
            "❓ Товар не найден. Доступно: `life`, `shield`",
            ephemeral=True
        )

@bot.tree.command(name="top", description="Топ пчёлок по мёду")
async def slash_top(interaction: discord.Interaction):
    c.execute("SELECT user_id, honey FROM bee_users ORDER BY honey DESC LIMIT 10")
    top = c.fetchall()
    
    if not top:
        await interaction.response.send_message("📊 Пока нет пчёлок с мёдом!", ephemeral=True)
        return
    
    embed = discord.Embed(title="🍯 **Топ пчёлок по мёду**", color=discord.Color.gold())
    for i, (user_id, honey) in enumerate(top, 1):
        user = interaction.guild.get_member(user_id)
        name = user.display_name if user else f"ID:{user_id}"
        
        medal = ""
        if i == 1:
            medal = "🥇 "
        elif i == 2:
            medal = "🥈 "
        elif i == 3:
            medal = "🥉 "
        
        embed.add_field(name=f"{medal}{i}. {name}", value=f"{honey} 🍯", inline=False)
    
    await interaction.response.send_message(embed=embed, ephemeral=True)

# ---------- НОВАЯ КОМАНДА ADDLIVES ----------
@bot.tree.command(name="addlives", description="⚠️ РИСК! Снять 2 жизни с себя")
async def slash_addlives(interaction: discord.Interaction):
    """Команда которая снимает 2 жизни с игрока"""
    role = discord.utils.get(interaction.guild.roles, name=ROLE_NAME)
    if not role or role not in interaction.user.roles:
        await interaction.response.send_message("🚫 Ты не пчёлка! Получи роль `пчелка`.", ephemeral=True)
        return
    
    lives, honey = get_user(interaction.user.id)
    
    if lives <= 0:
        await interaction.response.send_message("💀 Ты уже изгнан с пасеки! Нельзя применить команду.", ephemeral=True)
        return
    
    # Проверяем наличие щитов
    shield_amount = get_shield(interaction.user.id)
    damage = 2
    new_lives = lives - damage
    
    if shield_amount > 0:
        # Щиты защищают
        shields_used = min(shield_amount, damage)
        for _ in range(shields_used):
            remove_shield(interaction.user.id)
        new_lives = lives - (damage - shields_used)
        
        if new_lives <= 0:
            # Бан
            success = await ban_user(interaction.user, interaction.guild, "Использовал addlives")
            if success:
                embed = discord.Embed(
                    title="⚠️ **ПОТЕРЯ ЖИЗНЕЙ**",
                    description=f"{interaction.user.mention} использовал команду `/addlives`",
                    color=discord.Color.dark_red()
                )
                embed.add_field(name="📊 Результат", value=f"🛡️ Щиты поглотили {shields_used} урона!\n💀 Но жизней не осталось!\n💀 Ты изгнан с пасеки!", inline=False)
                await interaction.response.send_message(embed=embed, ephemeral=True)
                await interaction.channel.send(f"💀 {interaction.user.mention} изгнан с пасеки за использование `/addlives`!")
            else:
                embed = discord.Embed(
                    title="⚠️ **ПОТЕРЯ ЖИЗНЕЙ**",
                    description=f"{interaction.user.mention} использовал команду `/addlives`",
                    color=discord.Color.orange()
                )
                embed.add_field(name="📊 Результат", value=f"🛡️ Щиты поглотили {shields_used} урона!\n❤️ Жизней осталось: {new_lives}\n⚠️ Не удалось забанить (нет прав)", inline=False)
                await interaction.response.send_message(embed=embed, ephemeral=True)
        else:
            update_user(interaction.user.id, lives=new_lives, honey=honey)
            embed = discord.Embed(
                title="⚠️ **ПОТЕРЯ ЖИЗНЕЙ**",
                description=f"{interaction.user.mention} использовал команду `/addlives`",
                color=discord.Color.orange()
            )
            embed.add_field(name="📊 Результат", value=f"🛡️ Щиты поглотили {shields_used} урона!\n❤️ Потеряно {damage - shields_used} жизней!\n❤️ Осталось жизней: {new_lives}", inline=False)
            await interaction.response.send_message(embed=embed, ephemeral=True)
    else:
        # Нет щитов
        if new_lives <= 0:
            # Бан
            success = await ban_user(interaction.user, interaction.guild, "Использовал addlives")
            if success:
                embed = discord.Embed(
                    title="⚠️ **ПОТЕРЯ ЖИЗНЕЙ**",
                    description=f"{interaction.user.mention} использовал команду `/addlives`",
                    color=discord.Color.dark_red()
                )
                embed.add_field(name="📊 Результат", value=f"❤️ Потеряно {damage} жизней!\n💀 Жизней не осталось!\n💀 Ты изгнан с пасеки!", inline=False)
                await interaction.response.send_message(embed=embed, ephemeral=True)
                await interaction.channel.send(f"💀 {interaction.user.mention} изгнан с пасеки за использование `/addlives`!")
            else:
                update_user(interaction.user.id, lives=new_lives, honey=honey)
                embed = discord.Embed(
                    title="⚠️ **ПОТЕРЯ ЖИЗНЕЙ**",
                    description=f"{interaction.user.mention} использовал команду `/addlives`",
                    color=discord.Color.orange()
                )
                embed.add_field(name="📊 Результат", value=f"❤️ Потеряно {damage} жизней!\n❤️ Жизней осталось: {new_lives}\n⚠️ Не удалось забанить (нет прав)", inline=False)
                await interaction.response.send_message(embed=embed, ephemeral=True)
        else:
            update_user(interaction.user.id, lives=new_lives, honey=honey)
            embed = discord.Embed(
                title="⚠️ **ПОТЕРЯ ЖИЗНЕЙ**",
                description=f"{interaction.user.mention} использовал команду `/addlives`",
                color=discord.Color.orange()
            )
            embed.add_field(name="📊 Результат", value=f"❤️ Потеряно {damage} жизней!\n❤️ Осталось жизней: {new_lives}", inline=False)
            await interaction.response.send_message(embed=embed, ephemeral=True)

@bot.tree.command(name="night_stats", description="Показать статистику ночных ивентов")
async def slash_night_stats(interaction: discord.Interaction):
    reset_night_counter()
    is_night = "Да" if is_night_time() else "Нет"
    remaining = MAX_EVENTS_PER_NIGHT - night_events_count if is_night_time() else "Не ограничено"
    
    embed = discord.Embed(
        title="🌙 **Ночная статистика**",
        description=f"Время: {NIGHT_START_HOUR}:00 - {NIGHT_END_HOUR}:00",
        color=discord.Color.blue()
    )
    embed.add_field(name="🌃 Сейчас ночь", value=is_night, inline=True)
    embed.add_field(name="📊 Ивентов за ночь", value=f"{night_events_count}/{MAX_EVENTS_PER_NIGHT}", inline=True)
    embed.add_field(name="⏳ Осталось", value=str(remaining), inline=True)
    
    await interaction.response.send_message(embed=embed, ephemeral=True)

# ---------- АДМИН-КОМАНДЫ ----------
@bot.tree.command(name="test_event", description="[ПАСЕЧНИК] Принудительный запуск ивента")
async def slash_test_event(interaction: discord.Interaction):
    if not is_admin(interaction.user):
        await interaction.response.send_message(f"🚫 Только пасечники могут использовать эту команду! Нужна роль `{ADMIN_ROLE_NAME}`.", ephemeral=True)
        return
    
    await interaction.response.send_message("🧪 Запускаю тестовый ивент...", ephemeral=True)
    await send_single_event(interaction.channel)

@bot.tree.command(name="reset_lives", description="[ПАСЕЧНИК] Сбросить жизни игроку или всем")
@app_commands.describe(member="Игрок (оставь пустым для всех)")
async def slash_reset(interaction: discord.Interaction, member: discord.Member = None):
    if not is_admin(interaction.user):
        await interaction.response.send_message(f"🚫 Только пасечники могут использовать эту команду! Нужна роль `{ADMIN_ROLE_NAME}`.", ephemeral=True)
        return
    
    if not member:
        bee_role = discord.utils.get(interaction.guild.roles, name=ROLE_NAME)
        if bee_role:
            count = 0
            for m in bee_role.members:
                update_user(m.id, lives=10, honey=0)
                c.execute("DELETE FROM shields WHERE user_id = ?", (m.id,))
                count += 1
            conn.commit()
            await interaction.response.send_message(f"🔄 Сброшены жизни, мёд и защита {count} пчёлкам!", ephemeral=True)
        else:
            await interaction.response.send_message("❌ Роль 'пчелка' не найдена!", ephemeral=True)
    else:
        update_user(member.id, lives=10, honey=0)
        c.execute("DELETE FROM shields WHERE user_id = ?", (member.id,))
        conn.commit()
        
        try:
            await interaction.guild.unban(member)
            await interaction.followup.send(f"✅ {member.mention} разбанен и возвращён на пасеку!", ephemeral=False)
        except:
            pass
        
        await interaction.response.send_message(f"🔄 {member.mention} сброшены жизни до 10, мёд до 0 и защита удалена", ephemeral=True)

@bot.tree.command(name="modify_lives", description="[ПАСЕЧНИК] Выдать или забрать жизни")
@app_commands.describe(member="Игрок", amount="Количество жизней (+ выдать, - забрать)")
async def slash_modify_lives(interaction: discord.Interaction, member: discord.Member, amount: int):
    if not is_admin(interaction.user):
        await interaction.response.send_message(f"🚫 Только пасечники могут использовать эту команду! Нужна роль `{ADMIN_ROLE_NAME}`.", ephemeral=True)
        return
    
    lives, honey = get_user(member.id)
    new_lives = lives + amount
    if new_lives < 0:
        new_lives = 0
    update_user(member.id, lives=new_lives)
    
    action = "выдал" if amount > 0 else "забрал"
    await interaction.response.send_message(f"🔄 Пасечник {action} {abs(amount)} жизней {member.mention}!\n❤️ Теперь жизней: {new_lives}", ephemeral=True)

@bot.tree.command(name="modify_honey", description="[ПАСЕЧНИК] Выдать или забрать мёд")
@app_commands.describe(member="Игрок", amount="Количество мёда (+ выдать, - забрать)")
async def slash_modify_honey(interaction: discord.Interaction, member: discord.Member, amount: int):
    if not is_admin(interaction.user):
        await interaction.response.send_message(f"🚫 Только пасечники могут использовать эту команду! Нужна роль `{ADMIN_ROLE_NAME}`.", ephemeral=True)
        return
    
    lives, honey = get_user(member.id)
    new_honey = honey + amount
    if new_honey < 0:
        new_honey = 0
    update_user(member.id, honey=new_honey)
    
    action = "выдал" if amount > 0 else "забрал"
    await interaction.response.send_message(f"🍯 Пасечник {action} {abs(amount)} мёда {member.mention}!\n🍯 Теперь мёда: {new_honey}", ephemeral=True)

# ---------- ИВЕНТЫ ----------
async def send_single_event(channel):
    events = [
        {
            "name": "🐻 Медведь напал на пасеку!",
            "text": "Огромный медведь прорвал ограду и рвётся к ульям! Что будешь делать?",
        },
        {
            "name": "🌪️ Торнадо приближается!",
            "text": "Вдали видно приближающийся смерч! Нужно срочно спасать ульи!",
        },
        {
            "name": "🔥 Лесной пожар!",
            "text": "Из-за жары начался пожар в соседнем лесу. Огонь быстро распространяется!",
        },
        {
            "name": "🐝 Рой ос-захватчиков",
            "text": "Агрессивные осы атакуют пасеку и пытаются украсть мёд!",
        },
        {
            "name": "⛈️ Сильный град",
            "text": "Небо потемнело, начался сильный град. Ульи в опасности!",
        },
        {
            "name": "🕷️ Гигантский паук",
            "text": "Огромный паук сплёл паутину прямо над твоим ульем!",
        }
    ]
    
    event = random.choice(events)
    bee_role = discord.utils.get(channel.guild.roles, name=ROLE_NAME)
    
    night_info = ""
    if is_night_time():
        remaining_night = MAX_EVENTS_PER_NIGHT - night_events_count
        night_info = f"\n🌙 **Ночной режим:** Осталось ивентов на ночь: {remaining_night}/{MAX_EVENTS_PER_NIGHT}"
    
    embed = discord.Embed(
        title=f"📢 **Событие от Веселого пасечника!**",
        description=f"### {event['name']}\n\n{event['text']}\n\n**Выбери действие:**\n"
                    f"🏃‍♂️ **УБЕЖАТЬ** - 90% успех, 0 мёда\n"
                    f"🛡️ **ЗАЩИТИТЬСЯ** - 50% успех, +1 мёд\n"
                    f"⚔️ **АТАКОВАТЬ** - 5% успех, +10 мёда\n\n"
                    f"⚠️ **Внимание!** Атака на природные явления (торнадо, пожар, град) = -2 жизни!\n"
                    f"⚠️ **Игнорирование события = -1 жизнь!**\n"
                    f"⚠️ **При 0 жизней - немедленный бан!**{night_info}",
        color=discord.Color.orange()
    )
    embed.set_footer(text="У тебя 45 секунд! Нажми на кнопку с действием.")
    
    await channel.send(f"{bee_role.mention} **НОВОЕ СОБЫТИЕ!** Не игнорируй, иначе потеряешь жизнь!")
    
    view = EventButtons(event, bee_role)
    await channel.send(embed=embed, view=view)
    
    await view.wait()
    
    punished_users = []
    banned_users = []
    
    if bee_role:
        for member in bee_role.members:
            if member.id not in view.responded_users and not member.bot:
                lives, honey = get_user(member.id)
                
                if lives <= 0:
                    continue
                
                shield_amount = get_shield(member.id)
                
                if shield_amount > 0:
                    remove_shield(member.id)
                    punished_users.append(f"🛡️ {member.mention} - щит спас, жизнь не снята")
                else:
                    new_lives = lives - 1
                    update_user(member.id, lives=new_lives, honey=honey)
                    
                    if new_lives <= 0:
                        success = await ban_user(member, channel.guild, "Игнорирование событий")
                        if success:
                            banned_users.append(f"💀 {member.mention} - потерял последнюю жизнь и изгнан")
                        else:
                            punished_users.append(f"⚠️ {member.mention} - потерял последнюю жизнь, но бан не удался (нет прав)")
                    else:
                        punished_users.append(f"⚠️ {member.mention} - потерял 1 жизнь, осталось: {new_lives}")
    
    if punished_users or banned_users:
        result_embed = discord.Embed(
            title="🐝 **ПЛОХИЕ ПЧЁЛКИ**",
            description="Кто проигнорировал событие и был наказан:",
            color=discord.Color.red()
        )
        
        if punished_users:
            result_embed.add_field(name="📋 Потеряли жизни", value="\n".join(punished_users[:20]), inline=False)
        
        if banned_users:
            result_embed.add_field(name="💀 Изгнаны с пасеки", value="\n".join(banned_users), inline=False)
        
        await channel.send(embed=result_embed)
    else:
        await channel.send("✅ **Все пчёлки отреагировали на событие! Молодцы!**")
    
    await channel.send("⏰ **Событие завершено!** Ждите следующего...")

async def event_loop():
    await bot.wait_until_ready()
    channel = bot.get_channel(CHANNEL_ID)
    if not channel:
        print(f"⚠️ Канал с ID {CHANNEL_ID} не найден! Проверь CHANNEL_ID")
        return
    
    print(f"✅ Пасечник запущен в канале #{channel.name}")
    print(f"📊 Лимиты:")
    print(f"   - Днём: {MAX_EVENTS_PER_HOUR} ивентов в час")
    print(f"   - Ночью ({NIGHT_START_HOUR}:00-{NIGHT_END_HOUR}:00): {MAX_EVENTS_PER_NIGHT} ивентов за всю ночь")
    print(f"👑 Админ-роль: {ADMIN_ROLE_NAME}")
    print(f"🐝 Роль игроков: {ROLE_NAME}")
    
    while not bot.is_closed():
        if can_send_event():
            record_event()
            await send_single_event(channel)
            interval = get_next_interval()
            
            time_info = "ночью" if is_night_time() else "днём"
            print(f"⏱️ Следующий ивент через {interval // 60} минут ({time_info})")
            
            await asyncio.sleep(interval)
        else:
            if is_night_time():
                print(f"⏰ Ночной лимит: {MAX_EVENTS_PER_NIGHT} ивента за ночь. Ожидание утра...")
                now = datetime.now()
                night_end = now.replace(hour=NIGHT_END_HOUR, minute=0, second=0, microsecond=0)
                if now.hour >= NIGHT_END_HOUR:
                    night_end += timedelta(days=1)
                wait_seconds = (night_end - now).total_seconds()
                await asyncio.sleep(wait_seconds)
            else:
                print("⏰ Достигнут лимит 3 ивента в час. Ожидание 5 минут...")
                await asyncio.sleep(300)

# ---------- ЗАПУСК ----------
@bot.event
async def on_ready():
    print("=" * 40)
    print("   🐝 Веселый Пасечник запущен! 🐝")
    print("=" * 40)
    print(f"✅ Бот: {bot.user}")
    print(f"📡 Слеш-команды синхронизированы")
    print(f"👑 Админ-роль: {ADMIN_ROLE_NAME}")
    print(f"🐝 Роль игроков: {ROLE_NAME}")
    print(f"💡 Команды: /help, /profile, /shop, /buy, /top, /addlives, /night_stats")
    print(f"👑 Админ-команды:")
    print(f"   - /test_event - тестовый ивент")
    print(f"   - /reset_lives - сброс всех жизней")
    print(f"   - /modify_lives @ник +5 - выдать жизни")
    print(f"   - /modify_lives @ник -3 - забрать жизни")
    print(f"   - /modify_honey @ник +10 - выдать мёд")
    print(f"   - /modify_honey @ник -5 - забрать мёд")
    print("=" * 40)
    bot.loop.create_task(event_loop())

@bot.event
async def on_command_error(ctx, error):
    if isinstance(error, commands.CommandNotFound):
        await ctx.send("❓ Команда не найдена! Используй `/help`")

if __name__ == "__main__":
    bot.run(TOKEN)