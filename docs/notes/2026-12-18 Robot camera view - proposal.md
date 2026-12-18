# Seeing what a robot's camera sees: proposal

18 December 2026. Fleet, for Darren; robot side for Nitro. Not yet in the ICD except as an open item.

## What it is for

An operator looking at a robot that is blocked, stuck or behaving oddly wants to see what is in front of it before
walking over: a trolley, a person, a closed door, or nothing at all (a sensor fault). Each robot has a Stereolabs
ZED 2i stereo camera, which gives a colour image and a depth image.

## The approach: still pictures, not live video

The robot sends a still picture when asked, and on its own when it reports itself blocked or stuck. Not a video
stream:

- **Wi-Fi.** Robots pass through dead spots, and a hospital's Wi-Fi carries clinical traffic. A 1280 x 720 JPEG is
  about 100-200 KB, once. A video stream is that several times a second, for as long as someone watches.
- **Privacy.** A hospital corridor has patients, visitors and staff in it. A still taken for a reason, with people
  blurred before it leaves the robot, kept for a day and logged, is far easier to agree with the hospital than a
  camera anyone can watch.
- **One path.** It uses what the scan upload already uses (HTTPS to the FMS with the robot's token, through the
  robots' proxy), so nothing new is opened on the network.

For a closer look, **Watch** asks for one picture a second for 60 seconds, then stops by itself; pressed again, it
carries on. That covers "is it moving yet?" without a standing stream.

## How it works

1. **Asking.** The FMS sends a new custom instant action, `captureImage`: `imageId` (string), `reason`
   (`operator` or `blocked`), `maxWidth` (pixels, default 1280). The operator's **What it sees** button sends it;
   so does the FMS itself, once, when a robot reports `pathBlocked` or `stuck`, at most once a minute per robot.
2. **On the robot.** It takes the left camera's rectified image, finds people with the ZED SDK's person detection
   and blurs each one whole, not just faces (a face turned away still shows a patient), generously: the box with a
   margin, or the SDK's mask grown. It **fails closed**: if person detection is not running or has erred, it sends no
   picture (`FAILED`, "person detection not ready"), never an unblurred one. It encodes a JPEG. It may
   add a strip along the bottom with the nearest obstacle's distance straight ahead, from the depth image. Nothing is
   kept on the robot.
3. **Sending.** HTTPS POST to `/api/robots/images/{imageId}/`, `multipart/form-data`, field `image`, with the
   robot's FMS API token, as the scan grid. The action is `FINISHED` once the FMS has answered 200, or `FAILED` with
   the reason: no camera, camera fault, upload failed after 3 tries, or a `no_camera` zone (below).
4. **No-camera zones.** A new map zone kind, `no_camera`, drawn on the Sites page round patient rooms, bathrooms,
   theatres and anywhere else the hospital says. Inside one the robot refuses `captureImage` (`FAILED`, "camera not
   allowed here"); it still uses the camera to drive. It checks against its own pose, not only the FMS's view of
   where it is; the FMS greys the button out there too.
5. **In the FMS.** Pictures are kept 24 hours (a setting), then deleted. Each request and each view is in the audit
   log: who, which robot, when, why. Only people with a new capability, `robot.camera` (operators and site admins by
   default), can ask for or see one. Shown on the operator page: a **What it sees** button on each robot, the latest
   picture with its time and where the robot was, and the picture attached to a blocked or stuck alert.

## Hardware (Nitro, 18 December 2026)

- The ZED 2i connects by USB 3: a free USB 3 port on the Orin for each camera. Its depth starts at about 0.3 m, so
  the last 0.3 m in front of it is blind to depth. The 2.1 mm lens gives about 110 x 70 degrees; the 4 mm lens is
  much narrower.
- One camera cannot do both jobs well: for obstacles, forward at about 0.3-0.5 m, tilted down to see the floor
  ahead; for an operator's view, about 1 m up. Which and how many is Darren's hardware decision.
- The robot's driving stack uses no GPU, so the GPU is free for the ZED SDK; the limits are the Orin's 8 GB shared
  memory and the CPU time to handle depth. To be measured in the Orin stage (WIP-0003): depth at the SDK's lighter
  modes, person detection at a low rate, and their effect on state gaps and Nav2.
- In Gazebo there is no ZED model: GZ01 gets Gazebo's rgbd_camera and an IMU, publishing on the ZED ROS 2 wrapper's
  topic names, so the robot side does not change when the real camera comes. That tests the picture path, not person
  detection, which needs the real camera.

## Simulation

The FMS's own simulated robots answer `captureImage` with a plain picture drawn from the simulated floor (walls, the
robot's view cone, any obstacle in front), so the whole path can be tested without Gazebo. In Gazebo, a camera
plugin on GZ01 stands in for the ZED 2i; person blurring is tested with a person model.

## What is not in this

- No live video, no audio, no recording, no picture of the charging bay or a lift car unless asked.
- No automatic analysis by the FMS. A later step could have the robot say what blocks it ("person", "trolley") from
  the ZED SDK's object detection, in the `pathBlocked` description.
- Depth images are not sent: the picture with a distance strip is what a person needs.

## Decisions needed

| Question | Whose |
| --- | --- |
| The hospital's agreement: purpose, blurring, 24 h, who may look, signage on robots | Darren, with the hospital |
| Where `no_camera` zones are needed | Each site |
| Which camera(s), where mounted, and GPU headroom on the Orin for person detection alongside Nav2 | Nitro, Alex |
| Whether a blocked robot sends a picture by itself, or only when asked | Darren |
| Whether faces on screens and in reflections, which person detection does not catch, must be blurred too | Darren, with the hospital |
| How many cameras and where: one forward and low for obstacles, one higher for the operator's view, or one for both | Darren |

## Build order

1. ICD: `captureImage`, the upload, `no_camera` zones (Fleet, with Nitro's review).
2. FMS: upload endpoint, storage and expiry, audit, the capability, the button, the alert picture, simulated
   robots' pictures (Fleet).
3. Robot: the action, blurring, JPEG and upload, zone check (Nitro). Gazebo camera first, the ZED 2i on the bench
   after.
4. A live try on GZ01 in Gazebo, then on a real robot once the hospital has agreed.
