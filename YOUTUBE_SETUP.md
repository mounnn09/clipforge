# ClipForge YouTube Data API v3 Setup Guide

This guide walks you through connecting your YouTube channel to ClipForge using the official Google OAuth 2.0 desktop authentication flow.

---

## 1. Prerequisites

- A standard Google / YouTube Account.
- Access to the [Google Cloud Console](https://console.cloud.google.com/).
- ClipForge running locally on `http://127.0.0.1:8800`.

---

## 2. Google Cloud Console Configuration

### Step A: Create or Select a Google Cloud Project
1. Go to the [Google Cloud Console](https://console.cloud.google.com/).
2. In the top navigation bar, click the project dropdown and select **New Project**.
3. Name your project (e.g., `ClipForge Automation`) and click **Create**.

### Step B: Enable YouTube Data API v3
1. In the left navigation menu, navigate to **APIs & Services > Library**.
2. Search for `YouTube Data API v3`.
3. Click on **YouTube Data API v3** and click **Enable**.

### Step C: Configure OAuth Consent Screen
1. Navigate to **APIs & Services > OAuth consent screen**.
2. Choose **External** user type and click **Create**.
3. Fill in the required application details:
   - **App name:** `ClipForge Studio`
   - **User support email:** Your email address
   - **Developer contact information:** Your email address
4. Click **Save and Continue**.
5. On the **Scopes** step:
   - Click **Add or Remove Scopes**.
   - Select the following scopes:
     - `.../auth/youtube.upload` (Upload YouTube videos)
     - `.../auth/youtube.readonly` (View YouTube account details and analytics)
   - Click **Update** and then **Save and Continue**.
6. On the **Test users** step (**Critical!**):
   - Click **+ Add Users**.
   - Enter the exact Google email address associated with your YouTube channel.
   - Click **Add**, then **Save and Continue**.

---

## 3. Create OAuth 2.0 Client Credentials

1. Navigate to **APIs & Services > Credentials**.
2. Click **+ Create Credentials** at the top and select **OAuth client ID**.
3. In the **Application type** dropdown, select **Desktop app**.
4. Set the name to `ClipForge Desktop Client`.
5. Click **Create**.
6. In the confirmation dialog, click **Download JSON**.
7. Rename the downloaded file to:
   ```
   client_secret.json
   ```
8. Move this file into your local ClipForge secrets directory:
   ```
   clipforge/secrets/client_secret.json
   ```

---

## 4. Authorizing Your Channel in ClipForge

1. Open the ClipForge Dashboard at `http://127.0.0.1:8800`.
2. Click on the **🚀 Publishing Studio** tab in the top navigation.
3. Click the **Connect YouTube Channel** button.
4. A browser window will automatically open asking you to sign in with Google.
5. Select your Google account and channel.
6. If you see a warning screen *"Google hasn't verified this app"*:
   - Click **Advanced**.
   - Click **Go to ClipForge Studio (unsafe)**.
7. Click **Continue** to grant upload and read permissions.
8. The browser will confirm authentication, and ClipForge will securely store your credentials in:
   ```
   clipforge/secrets/token.json
   ```
9. The Publishing Studio will immediately update, displaying your channel name, avatar, subscriber count, and remaining daily upload quota.

---

## 5. API Quota & Rate Limits

- **Daily Quota:** Google allocates **10,000 units per day** for standard YouTube Data API projects.
- **Cost per Upload (`videos.insert`):** Approximately **1,600 units**.
- **Recommended Max Uploads:** ClipForge enforces a safety threshold of **6 uploads per 24 hours** to prevent exhausting API quota.
- **Quota Reset:** Quotas reset daily at midnight Pacific Time (PT).

---

## 6. YouTube Shorts Custom Thumbnail Policy

- **Desktop & Tablet:** Custom thumbnails uploaded via ClipForge apply to desktop browsers, tablet apps, search results, and playlists.
- **Mobile Shorts Shelf:** Per YouTube platform policy, the mobile Shorts feed dynamically extracts vertical frames from the video. To set a specific vertical frame on mobile, select the desired frame during upload in the YouTube mobile app.
- **Channel Verification:** Setting custom thumbnails requires your YouTube channel to be phone-verified under YouTube Studio Settings > Feature Eligibility.

---

## 7. Troubleshooting

| Issue | Cause | Solution |
| :--- | :--- | :--- |
| **"OAuth credentials not found"** | `client_secret.json` is missing from `clipforge/secrets/`. | Download JSON from Google Cloud Console, rename to `client_secret.json`, and place in `clipforge/secrets/`. |
| **"Access blocked: Authorization Error 403"** | Your Google account is not added as a Test User. | Go to Google Cloud Console > APIs & Services > OAuth consent screen > Test users > Add your email. |
| **"Quota Exceeded (403)"** | Daily 10,000 quota units have been consumed. | Wait for midnight Pacific Time reset, or request a quota increase via Google Cloud Console. |
| **"Thumbnail upload failed (400)"** | Channel is not phone-verified for custom thumbnails. | Phone-verify your channel in YouTube Studio > Settings > Channel > Feature Eligibility > Intermediate Features. |
