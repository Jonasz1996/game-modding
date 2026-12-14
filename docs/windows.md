# Windows & SMB

*English · [Nederlands](windows.nl.md)*

## Docker Desktop (WSL 2)

ModLab runs in Docker. On Windows that means **Docker Desktop with WSL 2**. The Windows one-liner offers
`winget install -e --id Docker.DockerDesktop`; restart if Windows asks, start Docker Desktop once, wait for
"Engine running" and run the one-liner again.

## Windows: share the game folder over SMB

ModLab reads and writes the game files through an SMB share on the game PC. This works whether ModLab runs on the game
PC itself or on another machine.

1. **Create a local user** for ModLab: Settings → Accounts → Other users → *Add account* → "I don't have this person's
   sign-in information" → *Add a user without a Microsoft account*. For example `modlab`, with a strong password.
2. Right-click the folder that contains your game (for example `D:\Games`) → **Properties** → **Sharing** tab →
   **Advanced Sharing…**
3. Tick **Share this folder** and use the share name `Mods`.
4. **Permissions** → remove *Everyone* → **Add…** → `modlab` → tick **Change** and **Read** → OK.
5. **Security** tab → **Edit…** → **Add…** → `modlab` → allow **Modify** → OK.
6. Your share is now `\\GAME-PC\Mods`, where `GAME-PC` is the computer name (Settings → System → About) or its IP
   address. If ModLab runs on another machine, allow *File and Printer Sharing* in the Windows firewall for your
   private network.

## Add the share in ModLab

Open ModLab → **Forza Horizon 6** → **FH6 Audio** → **01 · Game source**:

- Source type: **SMB (Windows share)**
- Server: `GAME-PC`
- Share: `Mods`
- User / password: the local user from step 1
- Game folder on the share: e.g. `Forza Horizon 6` (the folder that contains `media` and `mediapc`)

Click **Test connection**, then **Save**. All FH6 tools use this same source, and make a backup on the game PC before
they write anything.

## FH6 telemetry

In FH6: Settings → HUD and Gameplay → Data Out = On, IP = the machine running ModLab, port 5685 (UDP).

## Local AI (optional)

The AI assistant can use Ollama on your own Windows PC, with the GPU through WSL. ModLab finds Ollama on the same
machine at `http://host.docker.internal:11434` (set in `.env` as `MODLAB_OLLAMA_URL`, also changeable on the AI page).

Better **not while gaming**: the game and the AI share the same VRAM, which makes the game stutter or crash and the AI
slow. Click **⏸ Pause AI (gaming)** on the AI page before you start a game; queued AI tasks wait until you resume.
A cloud API (Anthropic or OpenAI-compatible) needs no GPU at all.
