# iqbot — IQ Option Termux Trading Bot

> ## ⚠️ PUBLIC REPO WARNING / পাবলিক রিপো সতর্কতা
> এই রিপোটা এখন **public** — সবাই কোড দেখতে পারে। তাই:
> - `.env` ফাইল, পাসওয়ার্ড, SSID, টোকেন **কখনোই commit/push করবে না**
> - `logs/` আর `data/` ফোল্ডারও commit করবে না (`.gitignore`-এ বাদ দেওয়া আছে)
> - পাসওয়ার্ড শুধু নিজের ফোনের লোকাল `.env`-এ থাকবে, চ্যাটেও পাঠাবে না
>
> This repository is **public**. Never commit `.env`, credentials, SSID,
> tokens, `logs/` or `data/`. Keep your password only in the local
> `.env` on your phone.

Termux (Android) থেকে চালানোর জন্য হালকা Python বট। মূল ফোকাস
**Turbo, Binary, Digital** অপশন; Margin-এর ইন্টারফেস আছে কিন্তু
যাচাই না হওয়া পর্যন্ত বন্ধ (disabled) থাকবে।

> **ঝুঁকির সতর্কতা:** Binary/turbo/digital অপশন উচ্চ-ঝুঁকির। কোনো
> স্ট্র্যাটেজিই লাভের গ্যারান্টি দেয় না — যেমন ৮০% পেআউটে শুধু
> ব্রেক-ইভেনেই ৫৫.৬%-এর বেশি উইন-রেট লাগে। প্রথমে অবশ্যই
> **PRACTICE (ডেমো)** অ্যাকাউন্ট দিয়ে যাচাই করো। মনে রাখো:
> অর্ডার সবসময় সিলেক্ট করা অ্যাকাউন্টে **লাইভ** যাবে — কোনো
> সিমুলেশন মোড নেই, PRACTICE-ই একমাত্র সেফটি। REAL-এ যেতে
> ডাবল গার্ড (`IQ_ALLOW_REAL` + `IQ_REAL_CONFIRM`) লাগবেই।
>
> **Unofficial API:** IQ Option-এর কোনো অফিসিয়াল ট্রেডিং API নেই।
> এই বট unofficial WebSocket প্রোটোকল ব্যবহার করে, যা যেকোনো সময়
> ভাঙতে পারে এবং ব্রোকারের শর্তের সঙ্গে সাংঘর্ষিক হতে পারে। নিজের
> দায়িত্বে ব্যবহার করো। প্রোটোকলের আকারগুলো এখনো **live server-এ
> যাচাই করা হয়নি (UNVERIFIED)** — প্রথম probe রানের পর ঠিক করা হবে।

## কী কী আছে

- HTTPS লগইন → SSID → WebSocket, হার্টবিট/timeSync, অটো-রিকানেক্ট,
  সাবস্ক্রিপশন পুনরায় চালু
- `PRACTICE` / `REAL` সুইচ — ডিফল্ট PRACTICE। অর্ডার সবসময়
  সিলেক্ট করা অ্যাকাউন্টে লাইভ যায় (সিমুলেশন মোড নেই)।
  REAL ট্রেডে দুটো আলাদা opt-in লাগে
  (`IQ_ALLOW_REAL=true` এবং `IQ_REAL_CONFIRM=I_UNDERSTAND_REAL_MONEY`)
- যেকোনো কারেন্সি পেয়ার সিলেক্ট/বদলানো যায় (`IQ_ASSET=EURUSD` ইত্যাদি)।
  Asset/active ID, পেআউট, মার্কেট খোলা-বন্ধ — সব সার্ভার থেকে লাইভ
  সংগ্রহ করে `data/assets.json`-এ ক্যাশ হয়। হার্ডকোড ID টেবিল নেই,
  কারণ পুরোনো ID দিয়ে ভুল ট্রেড হওয়ার ঝুঁকি থাকে
- Turbo (`option_type_id=3`), Binary (`option_type_id=1`), Digital
  (price stream থেকে `instrument_id`) — ট্রেড প্লেস, ট্র্যাক, রেজাল্ট
  সংগ্রহ, তারপর নিয়ম অনুযায়ী পরের ট্রেড
- Margin: আলাদা ইন্টারফেস, `IQ_ENABLE_MARGIN=false` ডিফল্টে বন্ধ
- রিস্ক গার্ড: max stake, max open trades, daily loss limit,
  max trades/day, duplicate-order block, kill-switch (`STOP` ফাইল)
- স্ট্র্যাটেজি প্লাগইন: `IQ_STRATEGY` দিয়ে শুধু নামে সিলেক্ট করা যায়
  (শুরুতে `ema_rsi`)। **সম্পূর্ণ সিগন্যাল তৈরি করে স্ট্র্যাটেজি** —
  সব ইন্ডিকেটর ও প্যারামিটার স্ট্র্যাটেজির ভেতরেই থাকে, বটে বা
  কার্ডে দেখা যায় না। বট কোনো সিগন্যাল বানায় না; স্ট্র্যাটেজি
  তৈরি সিগন্যাল (call/put + কারণ) দিলে বট সেটা যাচাই করে,
  রিস্ক গার্ড মেনে অর্ডার প্লেস/ট্র্যাক করে, রেজাল্ট সংগ্রহ করে
- `python bot.py` চালালেই সবার উপরে **ACCOUNT DETAILS কার্ড**:
  কানেকশন অবস্থা, PRACTICE/REAL মোড, আসল (real) ব্যালেন্স
  (অন্য মোডের ব্যালেন্সসহ), সিলেক্ট করা স্ট্র্যাটেজির নাম (শুধু নাম —
  প্যারামিটার কার্ডে থাকে না), অ্যাসেট, ট্রেড টাইপ, প্রতি ট্রেডের
  অ্যামাউন্ট, এক্সপায়ারি,
  LIVE ORDERS ব্যাজ, সব রিস্ক লিমিট, margin ও kill-switch অবস্থা।
  কার্ডের জন্য বট শুরুতে একবার লগইন করে শুধু ব্যালেন্স পড়ে
  (WebSocket get-balances, না হলে profile endpoint fallback)
  ডিসকানেক্ট করে (কোনো অর্ডার যায় না); লগইন ব্যর্থ হলেও কার্ড
  ও মেনু দেখাবে, এররের কারণসহ
- প্রতিটা ট্রেডের জার্নাল: `data/trades.jsonl`
- Probe মোড: পাসওয়ার্ড/SSID বাদ দিয়ে (redacted) WebSocket ফ্রেম
  `logs/probe-*.jsonl`-এ সেভ করে, যাতে নিরাপদে শেয়ার করে
  প্রোটোকল ঠিক করা যায়

## Termux-এ ইনস্টল ও চালানো

Termux F-Droid বা অফিসিয়াল GitHub release থেকে ইনস্টল করো। তারপর:

```sh
pkg update && pkg upgrade -y
pkg install -y python git
git clone https://github.com/mehedi42x/iqbot.git
cd iqbot
python setup.py
nano .env
```

`python setup.py` নিজে নিজেই সব করে দেবে: Termux-এর দরকারি
সিস্টেম প্যাকেজ (git, nano, ca-certificates), সব Python প্যাকেজ
(`requirements.txt`), `.env` ফাইল তৈরি (আগেরটা থাকলে ছোঁবে না),
`logs/`/`data/` ফোল্ডার, শেষে যাচাই। শুধু দেখতে চাইলে
`python setup.py --preview`, যাচাই করতে `python setup.py --check`।

`.env`-এ নিজের `IQ_EMAIL` / `IQ_PASSWORD` বসাও। বাকি সেটিং আপাতত
ডিফল্টই রাখো (`IQ_ACCOUNT_MODE=PRACTICE`)। অর্ডার সবসময় লাইভ
যাবে সিলেক্ট করা অ্যাকাউন্টে, তাই PRACTICE-এ থাকাটাই সেফটি।
**`.env` কখনো commit করবে না, পাসওয়ার্ড কাউকে পাঠাবে না।**

সবচেয়ে সহজ: শুধু `python bot.py` চালালে প্রথমেই উপরে
ACCOUNT DETAILS কার্ড (ব্যালেন্স, মোড, স্ট্র্যাটেজি, প্রতি ট্রেডের
অ্যামাউন্টসহ সবকিছু), তার নিচে সুন্দর Termux মেনু আসবে —
সেখান থেকেই সব কাজ করা যায়। Balance/Auto/Trade/Probe চালানোর
পর কার্ডের ব্যালেন্স নিজে নিজে রিফ্রেশ হবে। অথবা ধাপে ধাপে কমান্ড দিয়েও চালানো যায়:

```sh
# 0) ইন্টার‌্যাক্টিভ মেনু
python bot.py

# 1) কনফিগ চেক (নেটওয়ার্ক ছাড়া, পাসওয়ার্ড দেখায় না)
python bot.py doctor

# 2) প্রথম live যাচাই: redacted ফ্রেম ক্যাপচার
python bot.py probe --seconds 60

# 3) অ্যাসেট ক্যাটালগ ও ব্যালেন্স দেখা
python bot.py assets
python bot.py balance

# 4) একটা ম্যানুয়াল ট্রেড — PRACTICE-এ লাইভ ডেমো অর্ডার যাবে
python bot.py trade --direction call --asset EURUSD --trade-type turbo

# 5) অটো লুপ — সিগন্যাল পেলেই PRACTICE-এ লাইভ অর্ডার
python bot.py auto --iterations 20
```

অটো লুপ থামাতে `Ctrl+C`, অথবা অন্য টার্মিনালে `touch STOP`
(kill switch)। আবার চালাতে `rm STOP`।

## Live-verification checklist (প্রথম রানের পর)

প্রোটোকল unverified, তাই প্রথম রানে এইগুলো মিলিয়ে দেখতে হবে।
`logs/probe-*.jsonl` ফাইলটা (redacted, নিরাপদ) দেখে ঠিক করা যাবে:

- [ ] `doctor` ঠিকঠাক দেখাচ্ছে, পাসওয়ার্ড masked
- [ ] `probe` লগইন করে SSID পাচ্ছে, WebSocket কানেক্ট হচ্ছে
- [ ] timeSync ফ্রেম আসছে, সার্ভার সময় মিলছে
- [ ] initialization রিপ্লাই থেকে asset catalog পার্স হচ্ছে
      (`python bot.py assets`-এ EURUSD-এর সঠিক ID/পেআউট)
- [ ] balances রিপ্লাই থেকে PRACTICE `user_balance_id` ঠিকমতো বাছাই হচ্ছে
- [ ] candle ডেটা আসছে, স্ট্র্যাটেজি সিগন্যাল তৈরি করছে (auto লুপ)
- [ ] PRACTICE-এ $1 turbo অর্ডার accepted হচ্ছে, trade id ফিরছে
- [ ] option-closed / position-changed ইভেন্টে রেজাল্ট + profit মিলছে
- [ ] binary অর্ডার একইভাবে যাচাই
- [ ] digital price stream থেকে `instrument_id` পাওয়া যাচ্ছে,
      তারপর PRACTICE digital অর্ডার যাচাই
- [ ] margin: probe ক্যাপচার দেখে আলাদাভাবে যাচাই না করে enable নয়

কোনো ধাপে আটকালে probe লগটাই প্রমাণ — অনুমান করে কোড বদলানো হবে না।

## কনফিগারেশন (.env)

| Variable | Default | মানে |
|---|---|---|
| `IQ_EMAIL`, `IQ_PASSWORD` | — | লগইন তথ্য, শুধু লোকাল `.env`-এ |
| `IQ_ACCOUNT_MODE` | `PRACTICE` | `PRACTICE` বা `REAL` |
| `IQ_ALLOW_REAL` | `false` | REAL-এর প্রথম opt-in |
| `IQ_REAL_CONFIRM` | — | REAL-এর দ্বিতীয় opt-in: `I_UNDERSTAND_REAL_MONEY` |
| `IQ_ASSET` | `EURUSD` | যেকোনো পেয়ার, যেমন `GBPUSD`, `EURUSD-OTC` |
| `IQ_TRADE_TYPE` | `turbo` | `turbo` / `binary` / `digital` / `margin` |
| `IQ_STRATEGY` | `ema_rsi` | স্ট্র্যাটেজি আইডি (`strategy/` ফোল্ডার থেকে; প্যারামিটার স্ট্র্যাটেজি ফাইলের ভেতরে, `.env`-এ নয়) |
| `IQ_AMOUNT` | `1` | প্রতি ট্রেডের স্টেক |
| `IQ_DURATION_MINUTES` | `1` | মেয়াদ (মিনিট) |
| `IQ_MAX_STAKE` | `5` | স্টেকের সর্বোচ্চ সীমা |
| `IQ_MAX_OPEN_TRADES` | `1` | একসাথে সর্বোচ্চ ওপেন ট্রেড |
| `IQ_DAILY_LOSS_LIMIT` | `10` | দিনে এই পরিমাণ লস হলে লুপ থামবে |
| `IQ_MAX_TRADES_PER_DAY` | `20` | দিনে সর্বোচ্চ ট্রেড সংখ্যা |
| `IQ_COOLDOWN_SECONDS` | `60` | ট্রেডের মাঝে বিরতি |
| `IQ_ENABLE_MARGIN` | `false` | margin যাচাইয়ের আগে চালু নয় |

> অর্ডার সবসময় সিলেক্ট করা অ্যাকাউন্টে লাইভ যায়। PRACTICE হলো
> ডেমো টাকা — সেটাই সেফটি। REAL অর্ডারের জন্য দুটো গার্ডই
> (`IQ_ALLOW_REAL=true` এবং
> `IQ_REAL_CONFIRM=I_UNDERSTAND_REAL_MONEY`) লাগবে, নইলে বট
> অর্ডার পাঠাতে অস্বীকার করবে।

## টেস্ট

```sh
python -m unittest discover -s tests -v
```

টেস্টগুলো সম্পূর্ণ offline (mock ফ্রেম) — নেটওয়ার্ক বা আসল
অ্যাকাউন্ট লাগে না।

## গঠন

```
iqbot/                  (repo root)
  bot.py                <- python bot.py চালালেই বট রান (মেনু + কমান্ড)
  setup.py              <- python setup.py চালালেই সব প্যাকেজ অটো ইনস্টল
  strategy/             <- শুধু স্ট্র্যাটেজি: সম্পূর্ণ সিগন্যাল তৈরি
                         (ইন্ডিকেটর+প্যারামিটার ভেতরে, timeframe ও
                         কয়টা candle লাগবে সেটাও স্ট্র্যাটেজি বলে)
    base.py             strategy interface (Candle / Signal)
    ema_rsi.py          স্টার্টার স্ট্র্যাটেজি
  main/                 <- বাকি সব লজিক A-Z (কানেকশন, কার্ড, রিস্ক,
                         অর্ডার প্লেস/ট্র্যাক/রেজাল্ট, ডিজাইন)
    main.py             CLI + মেনু orchestration
    design.py           Termux টার্মিনাল ডিজাইন (banner/menu/status)
    config.py           .env/পরিবেশ থেকে কনফিগ + REAL গার্ড
    redact.py           পাসওয়ার্ড/SSID/টোকেন লুকানো
    protocol.py         WebSocket ফ্রেমের আকার (UNVERIFIED, এক জায়গায়)
    client.py           লগইন, WebSocket, রিকানেক্ট, সাবস্ক্রিপশন
    assets.py           লাইভ asset catalog, ID/পেআউট/শিডিউল
    orders.py           turbo/binary/digital পেলোড, expiry, ট্র্যাকিং
    risk.py             স্টেক/লস/সংখ্যা সীমা, duplicate block, kill switch
    trader.py           অটো লুপ, রেজাল্ট সংগ্রহ, জার্নাল
    probe.py            redacted ফ্রেম ক্যাপচার
  tests/                offline unittest
  README.md  .env.example  .gitignore  requirements.txt  termux-setup.sh
```

নতুন স্ট্র্যাটেজি যোগ করতে `strategy/` ফোল্ডারে নতুন ফাইল বানাও:
স্ট্র্যাটেজি নিজের `candle_size_seconds` (timeframe) ও `min_candles`
ঘোষণা করবে, বট ঠিক সেই candle এনে দেবে, আর স্ট্র্যাটেজি তৈরি
`Signal(direction, reason)` বা `None` ফেরত দেবে। বাকি সব কাজ
(কানেকশন, অ্যাকাউন্ট কার্ড, রিস্ক, অর্ডার, ডিজাইন) `main/` ফোল্ডারেই
থাকবে — বট নিজে কোনো সিগন্যাল বানায় না।
