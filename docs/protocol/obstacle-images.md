# Obstacle photos

A robot with a camera photographs what it drives around and uploads the photos
after a mission. How to read what it photographed, and what it takes to see the
photos themselves.

**Applies to:** Classic robots with a camera (j7, j9 and similar). The Prime app
has no such review.

**How sure this is:** the requests and the encryption were read in the Classic
app 7.18.0. A Combo j9+ answered the list of photos. On a j7, another program
registered an app and decrypted its photos; the names it sent and received are the
ones used here. No photo has been decrypted with this library yet.

| I want to … | |
|---|---|
| know what the robot photographed | [List the photos of a mission](#list-the-photos-of-a-mission) |
| see the photos | [Read the photos](#read-the-photos) |
| find out why there are none | [When it goes wrong](#when-it-goes-wrong) |
| look up a field | [Reference](#reference) |

## List the photos of a mission

```python
review = await rest.get_mission_image_review(blid, mission_number)
print(review.status(), "until", review.expires_at())
for image in review.images:
    print(image.class_label, image.confidence)
```

`rest` is `account.classic_rest()`, `mission_number` is
[`mission.mission_number`](missions.md). A login is all it takes.

**These are photos from somebody's home.** Do not log ids, positions or times;
`repr()` of these objects leaves them out.

## Read the photos

Every photo is encrypted for each phone that is registered with the robot. A
program has to register like a phone, once, and can then read the photos of
missions after that. **Never the earlier ones.**

**Registering writes to the account and cannot be undone.** Ask the owner first.
Deleting the private key makes the registration useless.

```bash
pip install "roombapy-prime[images]"
```

```text
from roombapy_prime.obstacle_images import (
    decrypt_mission_images, read_bundle, register_device,
)

registration = await register_device(
    session, account.login_result, blid,
    app_id=app_id, fetch_epoch=fetch_epoch, cloud_env="prod",
)

review = await rest.get_mission_image_review(blid, mission_number, association_id=app_id)
url = await rest.get_mission_images_url(blid, mission_number, association_id=app_id)
files = read_bundle(await rest.download_mission_images(url))
photos = decrypt_mission_images(files, review, registration.key(), app_id)
```

- `app_id` must be the app id of the login that asks for the photos later. Keep
  it and the `registration` together, as safe as the password.
- `fetch_epoch` is needed only for a robot the account was never registered with
  (`user_cert` is false in the login); leave it out otherwise. It is yours to
  write: it sends the message it is given to the
  robot over the local network (topic `delta`) and returns the
  `epochseedencr` from the answer. This library has no local connection to
  Classic robots.
- `cloud_env` is the robot's own `cloudEnv`.

`roombapy_prime.obstacle_images` is **not part of the stable API** and may change
in any release. A complete program is the tool `roombapy-prime-obstacle-images`.

## When it goes wrong

| What you see | Why | What to do |
|---|---|---|
| `ReviewStatus.NO_IMAGES` | the robot photographed nothing, or the cloud has no review | nothing to do |
| `ReviewStatus.TIME_EXPIRED` | older than 7 days; the app stops showing it then | the data may still be there |
| HTTP 404 right after the mission | the cloud has not processed the photos yet | try again later |
| `get_mission_images_url()` is None though photos are listed | this app id has no registered key | register first |
| `ImageBundleError`: no image key for this app id | the mission was before the registration | take a later mission |
| `ImageBundleError`: unknown layout | nobody has seen the real one yet | report the message; it holds no secrets |
| fewer photos than `review.images` | a photo without key or file is left out | nothing to do |

## Reference

### Fields of the review

| Attribute | Is |
|---|---|
| `images` | the photos, see below |
| `status()` | in this order: `COMPLETED` (approved), `ERROR`, `TIME_EXPIRED`, `READY_FOR_REVIEW`, `NO_IMAGES` |
| `expires_at()` | 7 days after `creation_time` |
| `key_holders`, `holds_key(app_id)` | the app ids the photos are encrypted for |
| `file_types`, `schema_version`, `approval_status`, `upload_error` | as sent |

| Attribute of an image | Is |
|---|---|
| `class_label` | what it is: `shoes`, `cables`, `socks`, `pWaste` or `pet_waste`, others |
| `confidence` | how sure the robot was |
| `bounding_box`, `width`, `height` | where in the photo, in pixels |
| `pose`, `pmap_id`, `region_id`, `zone_id` | where in the home |
| `timestamp_us`, `event_type`, `event_id`, `image_id`, `name`, `taxonomy_name` | as sent |

### `odoaFeats` of a mission

`OdoaFeatures.levels` holds a number for each kind of obstacle. **They do not
count what the robot saw**: a Combo j9+ sent the same numbers, 0 and 2, for 20
missions in a row. What they mean is not known.

### The encryption

1. `CreateAppCertificate` on the address `httpProdSecBaseAuth` of the login
   answer: app id, user id, the epoch `1` and the public key, signed with the new
   key. `certification` in the answer is the certificate, as text.
2. Only when the login says `user_cert` false for the robot: the robot answers
   `getEpoch` on its local connection with `epochseedencr`, encrypted (AES-256,
   ECB, no padding) with the key from the request. Then `AssociateUserToRobot`
   with robot id, user id, that epoch and the certificate.
3. The downloaded file is a tar in gzip. `edek_list_kek` holds, for each app id,
   the key of `edek_list`, encrypted with RSA. `edek_list` holds the key of each
   photo. The list and the photos are AES-256-CBC, checked with SHA-256.

Approving a review in the app sends iRobot the decrypted keys. The library does
not offer that.

## Where this comes from

- The Classic app 7.18.0 (`libcore_jni.so`, `CloudCertificateManager`,
  `ObstacleDataFileManager`) and its sample answers.
- A Combo j9+ on 30 November 2026: the list held a photo, the address of the
  photos answered 404 for an app id without a key.
- A j7, firmware 24.29.3, app 7.18.0, on 31 December 2026, with a program of
  @BookCatKid ([#145](https://github.com/johnnyh1975/roombapy-prime/issues/145)):
  `algInfo` and `dc` in the certificate request, Base64 without line breaks, the
  epoch `1`, the certificate as text, `edek_list`, `edek_list_iv` and
  `edek_list_hash` in the file `edek_list`, and a decrypted list of `dek`,
  `dek_iv`, `image_id` and `image_hash`. Three photos matched their hashes. No
  recording of it is in this repository.
- **Not known:** the value the app sends as `cloudEnv`, and whether
  `AssociateUserToRobot` takes the same names; nobody has run that step.
- There is no call to take a registration back, neither in the app nor known
  elsewhere.
