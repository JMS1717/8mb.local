# F-Droid & IzzyOnDroid Submission Guide

The standalone Android app under `android/` is licensed under **GPL-3.0-or-later** (`android/LICENSE`), requests **no `INTERNET` permission**, contains **zero proprietary SDKs or trackers**, omits Google Play's `DependencyInfoBlock` (`dependenciesInfo.includeInApk = false`), and ships full Fastlane metadata under `fastlane/metadata/android/en-US/`.

## 1. Submit to the Official F-Droid Repository

1. Fork [`fdroid/fdroiddata`](https://gitlab.com/fdroid/fdroiddata) on GitLab (or open a Request for Packaging issue on [`fdroid/rfp`](https://gitlab.com/fdroid/rfp/-/issues/new?issuable_template=Request_For_Packaging)).
2. Copy `android/fdroid/com.jms1717.eightmblocal.yml` to `metadata/com.jms1717.eightmblocal.yml` in your `fdroiddata` fork.
3. Set `commit:` in the `Builds:` entry to the exact Git tag or commit SHA that includes `android/LICENSE`, `dependenciesInfo`, and `fastlane/metadata/android/` (for example, the next tagged release such as `v144.0.2` or the `main` commit SHA).
4. Open a Merge Request against `fdroid/fdroiddata` (`master`) and let F-Droid's CI run `fdroid lint` and `fdroid build com.jms1717.eightmblocal`.

F-Droid automatically pulls the app title, short description, full description, per-version changelogs, icon, feature graphic, and phone screenshots directly from `fastlane/metadata/android/en-US/` in this repository.

## 2. Optional: Fast-Track via IzzyOnDroid

While waiting for the official F-Droid review, you can also list the signed GitHub Release APKs on **IzzyOnDroid** (an F-Droid-compatible repository):

1. Open an inclusion request at [`IzzyOnDroid/repo`](https://gitlab.com/IzzyOnDroid/repo/-/issues/new).
2. Point to `https://github.com/JMS1717/8mb.local` (`android/LICENSE` = `GPL-3.0-or-later`), the GitHub Releases APK pattern `8mblocal-*-android.apk`, and `fastlane/metadata/android/en-US/`.

## 3. Releasing New Versions

Whenever you bump `VERSION` and cut a new Android release:
1. Add a short release note file at `fastlane/metadata/android/en-US/changelogs/<versionCode>.txt` (max 500 characters).
2. Push the tag (e.g., `v144.0.2`). F-Droid's `UpdateCheckMode: Tags` automatically detects the new tag and builds from source.
