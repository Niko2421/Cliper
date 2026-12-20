# Clipper

Paste a YouTube link of **your own video**. Sonnet 5.5 reads the transcript, picks the moments most likely to
take off, and cuts them into **vertical 1080x1920 MP4s with burned-in captions** (20-60 seconds each) for
Shorts, TikTok and Reels. The clips show up on a page where you preview and download them.

Everything runs free on GitHub (Pages for the site, Actions for the video work). The only cost is the AI,
roughly **$0.05-$0.10 per hour of video**.

## One-time setup (about 10 minutes)

### 1. Make the repo
1. On github.com click **New repository**, name it (e.g. `clipper`), set it to **Public**, click Create.
2. Click **uploading an existing file** and drag in everything from this folder, **including the hidden
   `.github` folder** (it holds the robot). If your file picker hides it, use GitHub Desktop or
   `git push` instead. Commit to the `main` branch.

### 2. Turn on the website
Repo **Settings > Pages > Build and deployment**: Source = *Deploy from a branch*, Branch = `main` / `(root)`, Save.
Your site will be at `https://YOUR-USERNAME.github.io/clipper/`.

### 3. Add your AI key
1. Get a key at [console.anthropic.com](https://console.anthropic.com) (add $5 of credit; set a monthly spend limit).
2. Repo **Settings > Secrets and variables > Actions > New repository secret**
   Name: `ANTHROPIC_API_KEY`, Value: your key.

### 4. Make your GitHub token (this is the "only me" lock)
1. GitHub **Settings > Developer settings > Personal access tokens > Fine-grained tokens > Generate new token**.
2. Repository access: **Only select repositories** > your clipper repo.
3. Permissions: **Actions: Read and write**, **Contents: Read**. Generate and copy it.
4. Open your site, expand **Setup**, paste `your-username/clipper` and the token, click Save.
   It's stored only in that browser. Do this once on each device you use.

## Using it
Paste a YouTube link, press **Make clips**. After 3-10 minutes the clips appear. **Download** saves the MP4 to
your computer; **Copy caption** copies the AI-written caption and hashtags for posting.

## If YouTube blocks the download
YouTube sometimes refuses downloads from GitHub's servers ("confirm you're not a bot"). Two fixes:

- **Run it on your own computer** (always works). Install Python, ffmpeg and `pip install -r requirements.txt`, then:
  ```bash
  export ANTHROPIC_API_KEY=your-key
  python clipper.py "https://www.youtube.com/watch?v=VIDEO_ID"
  ```
  Clips land in the `output/` folder. Already have the file? `python clipper.py --video my.mp4`
  (it transcribes with Whisper if you also `pip install faster-whisper`).
- **Give the robot your cookies**: export your YouTube cookies (Netscape format, e.g. with the
  "Get cookies.txt LOCALLY" browser extension) and save the text as a repo secret named `YT_COOKIES`.
  Use a throwaway Google account if you can, since YouTube can flag accounts used for automated downloading.

## Good to know
- **Public repo = public clips.** Anyone with the link can see the clips and the code. Your API key and
  token are never exposed. Don't run videos you wouldn't want public.
- Clip style: set `CLIP_MODE=fill` (env var, or `--mode fill`) to crop the middle of the frame instead of
  showing the full frame on a blurred background. Change the AI with `CLIP_MODE`'s sibling `CLIP_MODEL`.
- Releases (the Releases tab) store the MP4s. Delete old ones there if you ever want to free space.
- The AI call is set to automatically retry on a backup model if a safety filter ever declines a request.
