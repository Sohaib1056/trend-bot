"""Upload posts to a Facebook Page and Instagram via Meta's official Graph API."""
import os
import time

import requests

from . import config


def _url(path):
    return f"https://graph.facebook.com/{config.GRAPH_VERSION}/{path}"


def page_followers():
    """The Page's follower count (for the 10K giveaway counter), None if Facebook doesn't say."""
    if not (config.FB_PAGE_ID and config.FB_PAGE_TOKEN):
        return None
    try:
        r = requests.get(_url(config.FB_PAGE_ID), timeout=30, params={
            "fields": "followers_count,fan_count", "access_token": config.FB_PAGE_TOKEN})
        data = r.json()
        n = data.get("followers_count") or data.get("fan_count")
        return int(n) if n else None
    except Exception as e:
        print(f"[meta] follower count failed: {e}")
        return None


def ig_media(media_id):
    """(media_type, url) of an Instagram post: lets a post that only reached Instagram be retried on Facebook."""
    r = requests.get(_url(media_id), timeout=30, params={
        "fields": "media_type,media_url", "access_token": config.FB_PAGE_TOKEN})
    data = _check(r, "Instagram media lookup")
    return data.get("media_type", ""), data.get("media_url", "")


def _check(r, what):
    try:
        data = r.json()
    except Exception:
        data = {"raw": r.text[:300]}
    if r.status_code != 200 or "error" in data:
        raise RuntimeError(f"{what} failed (HTTP {r.status_code}): {data}")
    return data


# 12-14: Meta (Facebook, Instagram, WhatsApp) was down for hours and two slots were lost because every upload was
# tried only once. Temporary errors (5xx, 'retry later', processing failed, timeouts) are now tried again after a
# wait; a refusal (spam limit, bad token) never is. One shared time budget per run keeps the run inside its limit.
TRANSIENT = ("(HTTP 5", "is_transient': True", "ProcessingFailedError", "retry your request later",
             "Please retry", "Read timed out", "Connection aborted", "ConnectionError", "Max retries exceeded",
             "temporarily unavailable", "'code': 1,", "'code': 2,")
RETRY_WAITS = (60, 180, 360)  # seconds before the 2nd, 3rd and 4th try
_RETRY = {"budget": 600.0}    # seconds of waiting allowed in one run, for all uploads together


def transient(err):
    text = str(err)
    return any(k in text for k in TRANSIENT) and "368" not in text and "limit" not in text.lower()


def retry(fn, *args, what="upload", **kw):
    """fn(*args) again after a wait when Meta fails for a moment. Only safe steps go through here: a failed
    attempt must not have posted anything (Facebook Reel start/upload, Instagram container, photo upload)."""
    for wait in (0,) + RETRY_WAITS:
        if wait:
            if _RETRY["budget"] < wait:
                break
            _RETRY["budget"] -= wait
            print(f"[meta] {what}: Meta is having trouble -> trying again in {wait // 60} min")
            time.sleep(wait)
        try:
            return fn(*args, **kw)
        except Exception as e:
            last = e
            if not transient(e) or "publish failed" in str(e):  # a refusal, or it may already be live: stop
                raise
    raise last


def check_connection():
    """Read-only check that the Page token works and belongs to FB_PAGE_ID. Never posts."""
    if not (config.FB_PAGE_ID and config.FB_PAGE_TOKEN):
        print("[meta] FB_PAGE_ID / FB_PAGE_TOKEN not set -> skipping Facebook check")
        return False
    try:
        r = requests.get(_url("me"), params={"fields": "id,name", "access_token": config.FB_PAGE_TOKEN}, timeout=30)
        me = _check(r, "Facebook token check")
        if me.get("id") != config.FB_PAGE_ID:
            print(f"[meta] WARNING: token belongs to '{me.get('name')}' ({me.get('id')}), "
                  f"but FB_PAGE_ID is {config.FB_PAGE_ID}. Use the Page token, not the user token.")
            return False
        print(f"[meta] Facebook connected OK: page '{me.get('name')}'")
        if config.POST_TO_INSTAGRAM and config.IG_USER_ID:
            try:
                r = requests.get(_url(config.IG_USER_ID), timeout=30,
                                 params={"fields": "username", "access_token": config.FB_PAGE_TOKEN})
                print(f"[meta] Instagram connected OK: @{_check(r, 'Instagram check').get('username')}")
            except Exception as e:
                print(f"[meta] Instagram NOT connected: {e}")
        return True
    except Exception as e:
        print(f"[meta] {e}")
        return False


def post_facebook_photo(image_path, message):
    """Publishes the photo on the Page. Returns (photo_id, post_id)."""
    with open(image_path, "rb") as f:
        r = requests.post(_url(f"{config.FB_PAGE_ID}/photos"),
                          data={"message": message, "access_token": config.FB_PAGE_TOKEN},
                          files={"source": ("poster.jpg", f, "image/jpeg")}, timeout=120)
    data = _check(r, "Facebook photo upload")
    return data.get("id"), data.get("post_id")


def upload_hidden_facebook_photo(image_path):
    """Uploads an unpublished photo (only to get a public image URL for Instagram)."""
    with open(image_path, "rb") as f:
        r = requests.post(_url(f"{config.FB_PAGE_ID}/photos"),
                          data={"published": "false", "access_token": config.FB_PAGE_TOKEN},
                          files={"source": ("poster.jpg", f, "image/jpeg")}, timeout=120)
    return _check(r, "Hidden Facebook upload")["id"]


def photo_public_url(photo_id):
    r = requests.get(_url(photo_id), params={"fields": "images", "access_token": config.FB_PAGE_TOKEN}, timeout=30)
    images = _check(r, "Get photo URL").get("images", [])
    if not images:
        raise RuntimeError("Facebook did not return an image URL")
    return max(images, key=lambda i: i.get("width", 0))["source"]


def _ig_wait_publish(creation_id, what, tries=20, gap=5):
    """Wait until Instagram has processed a media container, then publish it. Returns media id."""
    _ig_wait(creation_id, tries, gap)
    r = requests.post(_url(f"{config.IG_USER_ID}/media_publish"),
                      data={"creation_id": creation_id, "access_token": config.FB_PAGE_TOKEN}, timeout=60)
    return _check(r, f"Instagram {what} publish")["id"]


def _ig_wait(creation_id, tries=20, gap=5):
    """Wait until Instagram has processed a media container (raises on a processing error)."""
    for _ in range(tries):
        s = requests.get(_url(creation_id), timeout=30,
                         params={"fields": "status_code,status", "access_token": config.FB_PAGE_TOKEN}).json()
        status = s.get("status_code")
        if status == "FINISHED":
            break
        if status == "ERROR":
            raise RuntimeError(f"Instagram processing error: {s}")
        time.sleep(gap)


def _ig_publish(data, what, tries=20, gap=5):
    """Instagram: create a media container, wait until Instagram has processed it, publish. Returns media id."""
    r = requests.post(_url(f"{config.IG_USER_ID}/media"), data={**data, "access_token": config.FB_PAGE_TOKEN},
                      timeout=60)
    return _ig_wait_publish(_check(r, f"Instagram {what} container")["id"], what, tries, gap)


def post_instagram(image_url, caption):
    return _ig_publish({"image_url": image_url, "caption": caption}, "photo")


def post_instagram_reel(video_path, caption, cover=None):
    """The same Reel on Instagram, uploaded straight from the file (Instagram could not fetch the Facebook copy);
    also shown in the profile grid. cover: jpg shown before it plays (owner, 12-11); if anything about the cover
    fails, the Reel goes up without it (never lost because of the cover)."""
    cover_url = None
    if cover and os.path.exists(cover):
        try:
            cover_url = photo_public_url(upload_hidden_facebook_photo(cover))
        except Exception as e:
            print(f"[meta] Instagram cover upload failed -> Reel without cover: {e}")

    def container(cover_url):
        data = {"media_type": "REELS", "upload_type": "resumable", "caption": caption, "share_to_feed": "true",
                "access_token": config.FB_PAGE_TOKEN}
        if cover_url:
            data["cover_url"] = cover_url
        r = requests.post(_url(f"{config.IG_USER_ID}/media"), timeout=60, data=data)
        creation_id = _check(r, "Instagram Reel container")["id"]
        with open(video_path, "rb") as f:
            body = f.read()
        r = requests.post(f"https://rupload.facebook.com/ig-api-upload/{config.GRAPH_VERSION}/{creation_id}",
                          data=body, timeout=300, headers={"Authorization": f"OAuth {config.FB_PAGE_TOKEN}",
                                                           "offset": "0", "file_size": str(len(body))})
        _check(r, "Instagram Reel upload")
        _ig_wait(creation_id, tries=40, gap=8)
        return creation_id

    try:
        creation_id = container(cover_url)
    except Exception as e:
        if not cover_url:
            raise
        print(f"[meta] Instagram Reel with cover failed -> again without the cover: {e}")
        creation_id = container(None)
    r = requests.post(_url(f"{config.IG_USER_ID}/media_publish"),
                      data={"creation_id": creation_id, "access_token": config.FB_PAGE_TOKEN}, timeout=60)
    return _check(r, "Instagram Reel publish")["id"]


def video_source(video_id):
    """Public mp4 URL of an uploaded video (used to cross-post Reels to Threads)."""
    for _ in range(12):
        r = requests.get(_url(video_id), params={"fields": "source", "access_token": config.FB_PAGE_TOKEN}, timeout=30)
        src = r.json().get("source")
        if src:
            return src
        time.sleep(10)
    return None


def set_reel_cover(video_id, cover):
    """Facebook: the cover photo of a posted Reel (owner, 12-11). Never raises: without it Facebook shows its own
    frame, as before."""
    if not cover or not os.path.exists(cover):
        return False
    for attempt in range(2):
        try:
            with open(cover, "rb") as f:
                r = requests.post(_url(f"{video_id}/thumbnails"), timeout=60,
                                  data={"is_preferred": "true", "access_token": config.FB_PAGE_TOKEN},
                                  files={"source": ("cover.jpg", f, "image/jpeg")})
            _check(r, "Facebook Reel cover")
            print("[meta] Facebook Reel cover set")
            return True
        except Exception as e:
            print(f"[meta] Facebook Reel cover not set (try {attempt + 1}): {str(e)[:200]}")
            if attempt == 0:
                time.sleep(20)  # the video may still be processing
    return False


def publish_reel(video_path, caption):
    """Facebook Page Reel: start upload session -> upload bytes -> finish & publish. Returns video id."""
    r = requests.post(_url(f"{config.FB_PAGE_ID}/video_reels"),
                      data={"upload_phase": "start", "access_token": config.FB_PAGE_TOKEN}, timeout=60)
    start = _check(r, "Reel start")
    video_id, upload_url = start["video_id"], start["upload_url"]
    with open(video_path, "rb") as f:
        body = f.read()
    r = requests.post(upload_url, data=body, timeout=300, headers={
        "Authorization": f"OAuth {config.FB_PAGE_TOKEN}", "offset": "0", "file_size": str(len(body))})
    _check(r, "Reel upload")
    r = requests.post(_url(f"{config.FB_PAGE_ID}/video_reels"), timeout=60, data={
        "upload_phase": "finish", "video_id": video_id, "video_state": "PUBLISHED",
        "description": caption, "access_token": config.FB_PAGE_TOKEN})
    _check(r, "Reel publish")
    print(f"[meta] Facebook Reel posted: {video_id}")
    return video_id


def publish(image_path, caption, ig_caption=None):
    """Post to both platforms. Returns dict of results; one failing does not stop the other.
    ig_caption: Instagram's own caption (max 5 hashtags, @handle), else the Facebook one."""
    result = {}
    fb_photo_id = None
    if config.POST_TO_FACEBOOK:
        try:
            fb_photo_id, post_id = retry(post_facebook_photo, image_path, caption, what="Facebook photo")
            result["facebook"] = post_id or fb_photo_id
            result["facebook_photo_id"] = fb_photo_id
            print(f"[meta] Facebook posted: {result['facebook']}")
        except Exception as e:
            result["facebook_error"] = str(e)
            print(f"[meta] {e}")
    if config.POST_TO_INSTAGRAM and config.IG_USER_ID:
        try:
            def ig():
                pid = fb_photo_id or upload_hidden_facebook_photo(image_path)
                return post_instagram(photo_public_url(pid), ig_caption or caption)
            result["instagram"] = retry(ig, what="Instagram photo")
            print(f"[meta] Instagram posted: {result['instagram']}")
        except Exception as e:
            result["instagram_error"] = str(e)
            print(f"[meta] {e}")
    return result
