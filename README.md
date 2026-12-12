# Meme Scout

Solana meme coin scanner and trading bot. It paper trades by default.

- `index.html` is the phone and desktop app, served by GitHub Pages.
- `memescout_bot.py` is the 24/7 computer version (Python 3.9+; live mode also needs `pip install cryptography`).

## Auto-updates (GitHub Pages)
1. On github.com, make a new repository named `memescout` and upload every file in this folder.
2. In the repository, go to Settings → Pages → Build and deployment. Set Source to "Deploy from a branch", pick `main` and `/ (root)`, then Save.
3. After a minute your app is at `https://<your-username>.github.io/memescout/`. Open it in Safari, then Share → Add to Home Screen.
4. Turn on two-factor login for your GitHub account. Whoever controls the repository controls the app.

From then on, any change pushed to this repository reaches your phone the next time you open the app. Your settings, history and bot wallet stay on your phone.

## Verify a version
Open Settings → Security check in the app. The file fingerprint must match the one published for that version.

Never commit `config.json`, `state.json` or `botwallet.key`. The `.gitignore` already blocks them.
