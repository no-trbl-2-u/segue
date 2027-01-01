# Letting segue change your YouTube playlists

Do this once (about 15 minutes, free). Menu names may differ slightly.

## Create the key file

1. Open <https://console.cloud.google.com> and sign in with the Google account
   that owns your playlists.
2. Click the project picker at the top, then **New project**. Call it `segue`,
   click **Create**, and make sure it is the selected project.
3. Open **APIs & Services > Library**, search for **YouTube Data API v3**, open
   it and click **Enable**.
4. Open **APIs & Services > OAuth consent screen** (it may be called
   **Google Auth Platform**) and click **Get started**.
5. Enter an app name (`segue`) and your email address. For the audience choose
   **External**. Finish and save.
6. Leave the publishing status as **Testing**. Under **Audience > Test users**,
   click **Add users** and add the exact Google account you will sign in with,
   typed in lowercase. An "Ineligible accounts not added" message is often a
   false alarm: refresh the page and check the **Test users** list.
7. Open **Clients** (or **Credentials > Create credentials > OAuth client ID**)
   and click **Create client**. For the application type choose **Desktop app**.
   Leave "Use this client for an AI-powered agent" unticked.
8. Click **Download JSON** right away; Google may not offer it again later.
9. In the segue folder, create a folder named `secrets` if there is none. Move
   the downloaded file into it and rename it to `client_secret.json`.
Keep that file to yourself. The `secrets` folder is never uploaded to GitHub.
segue needs no API key and no `.env` file; this file is all it uses.

## First run

Try a run that changes nothing:

    uv run segue apply <playlist> <code> --dry-run

`<code>` is the proposal code that `segue report` printed. Your browser opens:

1. Pick your account (and the channel that owns the playlist, if asked).
2. Google warns that it has not verified the app. That is expected, because it
   is your own app. Click **Continue** (or **Advanced**, then the link to go on).
3. Allow access to your YouTube account.

The terminal then lists the moves it would make. Run the same command without
`--dry-run` to make them.

## Signing in again

While the app is in **Testing**, Google ends the sign-in after 7 days. segue
notices and opens the browser again; repeat the three steps above.

## The daily allowance

Google gives 10,000 "units" a day. Each track moved, added or removed costs 50,
so about 190 changes a day. Reading a playlist costs almost nothing. The count resets at
midnight Pacific time. If it runs out during a reorder, run the same command the
next day and it carries on from where it stopped.

The playlist must be sorted **Manual** on YouTube, or it cannot be reordered.

To undo a reorder: `uv run segue restore <playlist>` returns to the order saved
before the latest `apply`, even if it took several days, and re-adds tracks it
removed. Tracks that `apply` added stay, at the end.
