# tAI-Chi performance results

From 6 test sessions in `recordings`: 3 × correct form, 1 × wrong poses, 1 × smoothness, 1 × endurance.

## 1. Pose detection

| Tolerance | Pose hit rate (Test 1) | False matches (Test 2) | Median time to match |
|---|---|---|---|
| 1.0 | 11/66 (17%) | 0/22 (0%) | 2.4 s |
| 1.3 (the app's setting) | 61/66 (92%) | 8/22 (36%) | 5.0 s |
| 1.6 | 63/66 (95%) | 10/22 (45%) | 2.6 s |

- Replay check: at the app's own tolerance the replay agrees with what the app did on 84 of 88 poses (95%).
- Deliberate mistakes clearly visible to the camera: 14 of 22 poses (the others were too small or hidden, so they test less).
- Hit rate: poses passed out of poses attempted, over all Test 1 runs. False matches: poses passed although the performer was making a deliberate mistake (Test 2). Time to match: from when the pose could first be held to when it was passed, for the poses passed.
- Other tolerances are a replay of the same recordings. The performer was following the app at 1.3, so a stricter replay gets only the time the performer actually spent on each pose.

## 2. Smoothness (wristbands)

| | Accuracy (3 classes) | Jerky movement caught | False 'jerky' while smooth | False 'jerky' while still |
|---|---|---|---|---|
| Model, held-out test at training (train_smoothness.py) | 72% of 2688 windows | | | |
| Live, bands' decisions (Test 3) | 407/457 (89%) | 167/178 (94%) | 15/178 (8%) | 15/101 (15%) |
| Live, the app's 'Jerky' message (share of time) | | 425/453 (94%) | 20/453 (4%) | 32/252 (13%) |

- Decisions from the first 2.5 s of each phase are left out: the bands judge the last 2 s of movement, so they still see the previous phase.
- 'Jerky' message: on screen when either band said jerky with at least 60% confidence in the last 1.5 s, as in the app.

Bands' decisions in Test 3 (rows: what the performer was asked to do; columns: what the band said):

| | said still | said smooth | said jerky |
|---|---|---|---|
| asked still | 79 | 7 | 15 |
| asked smooth | 2 | 161 | 15 |
| asked jerky | 0 | 11 | 167 |

Left band alone: accuracy 196/228 (86%).

Right band alone: accuracy 211/229 (92%).

## 3. System

| Measure | Result |
|---|---|
| Feedback latency (camera frame → feedback on screen) | median 199 ms, 95th percentile 252 ms, worst 442 ms |
| Feedback rate (updates per second) | median 9.0, 5th percentile 8.0, lowest 4 |
| Run time (2026-12-13_14-41-08_test_4) | 15.0 min, finished normally |
| Frame rate, first vs last 2 minutes | 8.0 → 8.9 per s (longest pause between frames 0.35 s) |

Latency broken down (median / 95th percentile):

- Waiting for the detector (camera → detector): 89 / 117 ms
- Pose detection and coaching: 105 / 142 ms
- Handing the feedback to the screen: 1 / 12 ms
- Plus up to 17 ms until the screen's next refresh (not measured).
- Latency is the delay of the feedback itself. Before a pose is passed the coach also waits, on purpose, for the pose's hold time (0.25–0.6 s) and 1.5 s after the previous pass.

## Appendix: each pose at tolerance 1.3

| # | Pose | Passed (Test 1) | Median time to match | False matches (Test 2) | Mistake asked for |
|---|---|---|---|---|---|
| 1 | Preparation (Wu-Chi) – Opening stance | 0/3 | – | 1/1 | Bend your left elbow sharply, hand up to your shoulder |
| 2 | Beginning – Hands up | 3/3 | 3.4 s | 1/1 | Bend your right elbow sharply, hand up to your shoulder |
| 3 | Beginning – Hands down | 3/3 | 1.8 s | 0/1 | Raise your left arm straight up above your head |
| 4 | Beginning – Hands hold a big ball | 3/3 | 3.1 s | 1/1 | Lock your right arm completely straight |
| 5 | Ward Off Left | 1/3 | 8.2 s | 0/1 | Bend your left knee deeply |
| 6 | Grasp the Bird's tail – Ward off right | 3/3 | 9.1 s | 0/1 | Bend your right knee deeply |
| 7 | Grasp the Bird's tail – Roll back | 3/3 | 0.3 s | 0/1 | Raise your left arm straight up above your head |
| 8 | Grasp the Bird's tail – Push | 3/3 | 5.7 s | 1/1 | Raise your right arm straight up above your head |
| 9 | Single whip | 3/3 | 1.6 s | 0/1 | Bend your left elbow sharply, hand up to your shoulder |
| 10 | Step Forward and Raise Hands | 3/3 | 11.0 s | 0/1 | Bend your left knee deeply |
| 11 | White Crane Spreads Wings | 3/3 | 16.8 s | 0/1 | Raise your left arm straight up above your head |
| 12 | Left Brush Knee and Push | 3/3 | 11.1 s | 1/1 | Lock your right arm completely straight |
| 13 | Hand Strums the Lute | 3/3 | 2.5 s | 0/1 | Bend your left elbow sharply, hand up to your shoulder |
| 14 | Left Brush Knee and Push 1 | 3/3 | 5.5 s | 0/1 | Lock your right arm completely straight |
| 15 | Right Brush Knee and Push 2 | 3/3 | 8.4 s | 0/1 | Raise your left arm straight up above your head |
| 16 | Left Brush Knee and Push 3 | 3/3 | 7.2 s | 1/1 | Bend your left elbow sharply, hand up to your shoulder |
| 17 | Hand Strums the Lute | 3/3 | 2.4 s | 0/1 | Bend your left knee deeply |
| 18 | Left Brush Knee and Push | 3/3 | 2.7 s | 0/1 | Raise your right arm straight up above your head |
| 19 | Twist, Deflect, Step, Parry and Punch | 3/3 | 0.9 s | 0/1 | Raise your right arm straight up above your head |
| 20 | Apparent Close Up, Push | 3/3 | 9.3 s | 1/1 | Raise your right arm straight up above your head |
| 21 | Cross Hands – Hands cross | 3/3 | 4.0 s | 0/1 | Lock your left arm completely straight |
| 22 | Cross Hands – Opening stance | 3/3 | 1.3 s | 1/1 | Bend your left elbow sharply, hand up to your shoulder |

## Sessions used

- `2026-12-13_14-17-35_test_1`: correct form
- `2026-12-13_14-21-27_test_1_2nd_go`: correct form
- `2026-12-13_14-24-40_test_1_3rd_go`: correct form
- `2026-12-13_14-31-54_test_2`: wrong poses
- `2026-12-13_14-35-20_test_3`: smoothness
- `2026-12-13_14-41-08_test_4`: endurance
