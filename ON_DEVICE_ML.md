# On-device machine learning on the wristbands

*A guide for the tAI-Chi team: what the bands' model is, how it works, and what we need to do to finish it.*

**Short version:** each wristband now runs a small neural network that decides, twice a second, whether that wrist is **still**, moving **smooth**ly, or moving in a **jerky** way. The code is written and builds, but the network has not been trained yet, because we are missing two kinds of recordings. [Part 4](#part-4-tutorial-finishing-the-model-step-by-step) lists exactly what to do, and [Part 5](#part-5-what-needs-to-be-done-and-by-whom) lists who does what.

## Contents

- [Part 1. The ideas you need](#part-1-the-ideas-you-need)
- [Part 2. How our model works](#part-2-how-our-model-works)
- [Part 3. Training data](#part-3-training-data)
- [Part 4. Tutorial: finishing the model, step by step](#part-4-tutorial-finishing-the-model-step-by-step)
- [Part 5. What needs to be done, and by whom](#part-5-what-needs-to-be-done-and-by-whom)
- [Part 6. Limits and honest caveats](#part-6-limits-and-honest-caveats)
- [Glossary](#glossary)
- [Troubleshooting](#troubleshooting)

---

## Part 1. The ideas you need

### 1.1 Rules versus learning from examples

There are two ways to make a computer decide whether a movement is smooth.

**Write the rule yourself.** For example: "if the rotation speed changes by more than 300 degrees per second between two readings, call it jerky." This is how most of the app works today: the pose coach compares joint angles against targets and tolerances that people chose.

**Show it examples and let it find the rule.** You give the computer many short pieces of movement, each marked with the right answer ("this one is smooth", "this one is jerky"), and it adjusts itself until its answers match. That is **machine learning**. It is useful when the rule is hard to write down. "Smooth" is a good example: an expert sees it instantly, but nobody can easily say which numbers define it.

### 1.2 Classification

Our model answers one question with one of a fixed set of answers:

| Answer | Meaning |
| --- | --- |
| **still** | the wrist is not moving: standing, holding a pose |
| **smooth** | Tai Chi done well: slow, continuous, relaxed |
| **jerky** | movement done badly: stop-start, rushed, stiff, shaky |

Picking one answer from a fixed list is called **classification**, and each answer is a **class**. Along with its answer, the model gives a **confidence**, for example "smooth, 92%".

### 1.3 Training and inference

A model's life has two phases:

- **Training** happens once, on a laptop. The model is shown labelled examples and adjusts itself. The result is a list of numbers called **weights**.
- **Inference** means using the trained model on new data. This happens on the band, over and over, while someone practises.

Training needs lots of data and computing power. Inference only needs the finished weights and a little arithmetic, which is why it fits on a tiny board.

### 1.4 Features: describing movement with a few numbers

The band's sensor (the **IMU**) gives six numbers, 20 times a second: acceleration along three axes (in g) and rotation speed around three axes (in degrees per second). Two seconds of that is 240 numbers, which is a lot to learn from and too fussy: the same movement done a little faster would look completely different.

So first we boil those 240 numbers down to a handful that describe the movement's *character*, such as "how fast is the wrist turning on average?" and "what was the most sudden change?". These summary numbers are called **features**. Choosing good ones is where knowledge of the problem comes in. [Section 2.3](#23-step-2-eight-features) lists ours.

### 1.5 A neural network, without the maths

A **neural network** turns features into an answer in two stages.

1. **The hidden layer.** It has 12 little units. Each one multiplies every feature by its own weight, adds the results, and squashes the total into the range −1 to 1. Each unit ends up detecting some pattern, such as "fast *and* sudden". Nobody tells a unit what to detect; training decides.
2. **The output layer.** It makes three scores, one per class, again as weighted sums, this time of the 12 hidden units. The scores are turned into percentages that add up to 100%. The biggest one is the answer, and its percentage is the confidence.

That is all a neural network is: weighted sums, a squashing step, more weighted sums. Ours has about 150 weights in total.

### 1.6 How training finds the weights

Training starts with random weights, so the first answers are nonsense. Then it repeats one step thousands of times:

1. Run every training example through the network.
2. Measure how wrong the answers are. A confident wrong answer counts as more wrong than an unsure one.
3. Nudge every weight slightly in the direction that makes the answers less wrong.

After a few thousand rounds the weights settle at values that get most examples right. The nudging method is called **gradient descent**; ours uses a common variant called Adam.

### 1.7 Testing honestly: held-out data and overfitting

A model can score perfectly on its training examples by effectively memorising them, then fail on anything new. This is called **overfitting**. A student who memorised last year's exam answers has the same problem.

The cure is to keep some data aside that the model **never sees during training** (the **held-out** or **test** data), and measure accuracy only on that. Our training script does this automatically. If a class has two or more sessions, it holds out a whole session, which is the most honest test, especially when that session is a different person. Otherwise it holds out the last quarter of the session.

### 1.8 What "on-device" means and why it matters

"On-device" means the inference runs on the band itself, not on the tablet. The band sends the tablet its *conclusion* ("smooth, 92%") rather than relying on the tablet to work it out. That is harder: the board has little memory and a slow processor, and the model had to be small and written carefully to fit. It is also what the course counts as on-device ML for the distinction. Together with the pose model running on the tablet, it is the "on-device ML in real time + ML on the tablet" distinction.

---

## Part 2. How our model works

### 2.1 The whole pipeline

```
 ON THE LAPTOP (once)                              ON EACH BAND (twice a second, forever)

 recorded sessions ──► train_smoothness.py          IMU, 20 readings/s
 (imu.csv + label)       │ cuts into 2 s windows      │
                         │ computes 8 features        ▼
                         │ trains the network       last 40 readings (2 s)
                         ▼                            │ smFeatures(): 8 features
                  smoothness_model.h  ──upload──►     │ smClassify(): neural network
                  (the weights)                       ▼
                                                    "smooth, 92%" ──Bluetooth──► tablet card
```

Both sides compute the features with the same maths. The Python version is for training; the C++ version runs on the band.

### 2.2 Step 1: a 2-second window

The band keeps its last **40 readings** (2 seconds at 20 readings per second). Every **10 new readings** (half a second) it makes a decision about those 40. So each decision looks at the last 2 seconds, and a new one arrives twice a second.

Two seconds is long enough to see whether a movement flows, and short enough to react while the move is still happening.

### 2.3 Step 2: eight features

| # | Feature | What it captures |
| --- | --- | --- |
| 1 | Average rotation speed | how fast the wrist is turning overall |
| 2 | Spread of rotation speed | steady speed, or varying |
| 3 | Peak rotation speed | the fastest moment |
| 4 | Average change in rotation between readings | how abruptly the turning changes, typically |
| 5 | Peak change in rotation between readings | the single most abrupt change |
| 6 | Average change in acceleration between readings | **jerk**: how suddenly the push on the wrist changes |
| 7 | Peak change in acceleration between readings | the sharpest jolt |
| 8 | Spread of the overall acceleration | how much the force on the wrist fluctuates |

How to think about them:

- **Features 4–7 are the heart of "smoothness".** Smooth movement changes gradually, so the change from one reading to the next stays small. Jerky movement produces large, sudden changes. Feature 6 is **jerk**, the smoothness metric our PRD names.
- **Features 1–3 give context.** A given amount of change is normal in a fast move and suspicious in a slow one, so the network needs to know the speed. They also separate *still* from *moving*.
- **None of them depends on how the band is turned on the wrist.** Each uses only the *size* of the rotation or acceleration, not its direction. So a band strapped on slightly rotated gives the same features.
- **Each feature is passed through log(1 + x)** before use. A still band's numbers are near 1 while a fast swing reaches hundreds; the logarithm squeezes that range so the network can compare them sensibly.

### 2.4 Step 3: the network

```
 8 features ──► 12 hidden units ──► 3 scores ──► percentages: still / smooth / jerky
```

Before the network, each feature is **standardised**: the average from the training data is subtracted and the result divided by the typical spread. This puts all eight on a similar scale, which makes training work better. Those averages and spreads are saved with the weights.

### 2.5 Step 4: telling the tablet

The band sends each decision to the tablet over Bluetooth, separately from the raw IMU stream. It is 4 bytes:

| Byte | Content |
| --- | --- |
| 0 | the class: 0 still, 1 smooth, 2 jerky, 255 = no trained model |
| 1 | confidence, 0–100 % |
| 2–3 | decision counter |

The app shows it on each band's card under **MOVEMENT (on-band model)**, for example **smooth 92%** (green) or **jerky 81%** (red). Until a model is trained it shows **not trained yet**.

### 2.6 The vibration motor problem

The motor shakes the band, and the sensor feels that as violent jerky movement. So:

- **On the band:** no decision is made from readings taken while the motor runs or within 150 ms after it stops.
- **In training:** the app logs every buzz in `haptics.csv`, and the training script throws away any window within about half a second of one. Otherwise a `smooth` session would contain buzz-shaken windows labelled smooth, and the model would learn that vibration counts as smooth.

### 2.7 Safety check: the band and the laptop must agree

Because the features are computed twice, once in Python and once in C++, a small difference between the two would quietly ruin the model on the band. So every time it trains, the script compiles the band's C++ code on the laptop, runs both versions on 60 real windows, and refuses to write the model if they disagree. (This check has already caught one real rounding bug.)

### 2.8 The files

| File | What it is |
| --- | --- |
| [`train_smoothness.py`](train_smoothness.py) | Training script, laptop only. Needs Python with numpy. |
| [`XIAOinterfaceAppTablet/smoothness.h`](XIAOinterfaceAppTablet/smoothness.h) | Feature maths and the network, as run on the band |
| [`XIAOinterfaceAppTablet/smoothness_model.h`](XIAOinterfaceAppTablet/smoothness_model.h) | The trained weights. Written by the script; don't edit by hand. Until training, a placeholder. |
| [`XIAOinterfaceAppTablet/XIAOinterfaceAppTablet.ino`](XIAOinterfaceAppTablet/XIAOinterfaceAppTablet.ino) | Band firmware: collects readings, calls the model, sends results |
| `ImuClient.kt`, `MainActivity.kt` (in the app) | Receive the decision and show it on the card |

No ML library is used: training is plain numpy and the band code is about 80 lines of C++. The network is small enough that a framework such as TensorFlow Lite Micro would add risk without adding anything.

---

## Part 3. Training data

### 3.1 Why the data matters most

The model learns *only* from what it is shown. If every `smooth` example is an expert, its idea of smooth is an expert's. If a `jerky` recording is really fine movement labelled wrongly, it learns the wrong thing and nothing in the code can fix that. Most of the remaining work is getting good recordings.

### 3.2 What each class needs

**Still.** The wrist not moving: the opening stance, holding a pose, arms resting. Change pose a few times so the band sees different angles, but keep the changes brief.

**Smooth.** Real Tai Chi done well, ideally from more than one person.

**Jerky.** The *same moves* done badly in ways the wrist can feel: pausing and restarting, rushing part of a move, stiff robotic arms, shaky hands, abrupt changes of direction. Two tips:

- Use the same moves as the smooth data, so the model learns the *quality* of the movement, not which move it is.
- Vary who does it and how. Jace or his sister deliberately exaggerating mistakes, plus a real beginner doing an honest attempt, covers more than one person repeating one fault.

### 3.3 Labelling

Label a session by typing **one word** in the app's **Notes** box when you start recording: `still`, `smooth` or `jerky`. The script reads it from there. You never label individual moments.

Sessions recorded without one of those words can be labelled when training, with `--label` (see [step 5](#step-5-train)).

### 3.4 What we already have

Eight sessions of Jace and his sister, about 25 minutes in total, all with good IMU data from both bands:

| Session | Who | Move labels in Drive |
| --- | --- | --- |
| `2026-11-24_17-00-01_initial_collection` | not recorded | no |
| `2026-11-24_17-20-09_jace_s_collection_2` | Jace | no |
| `2026-11-28_11-38-28_jace_s_collection_3` | Jace | yes |
| `2026-11-28_13-24-54_jace_s_collection_4` | Jace | yes |
| `2026-11-28_13-28-34_jace_s_collection_5` | Jace | moves 1–29 only |
| `2026-11-28_13-12-15_sister_s_collection` | sister | no |
| `2026-11-28_13-16-05_sister_s_collection_2` | sister | yes |
| `2026-11-28_13-19-33_sister_s_collection_3` | sister | yes |

They were recorded before the motor was fitted, so they contain no buzzes.

Where move labels exist (the `labels.csv` files from the "tAI-Chi data" Drive folder, now copied next to each session), the script keeps only the stretch where the form is being performed, from move 2 to 5 seconds after the last labelled move. This drops walking into place and the still opening stance.

**What we're missing:** these sessions can only be `smooth` data. There is almost no standing still in them (1–2% of the time) and no deliberately bad movement. The script will not train until each class has at least 40 windows (about 30 seconds from one band); aim for 2 minutes or more.

---

## Part 4. Tutorial: finishing the model, step by step

Commands are for a Mac, run in Terminal. On Windows, use `tablet.cmd` instead of `bash ./tablet.sh`.

### Step 1. Put the current firmware on both bands

If the bands already show a **MOVEMENT** line (saying "not trained yet") in the app, skip this.

Plug in one band, then:

```
cd tAI-Chi-repo
arduino-cli board list
```

Find the line saying `Seeed XIAO nRF52840 Sense` and note its port, such as `/dev/cu.usbmodem1101`. Then upload, replacing `PORT`:

```
# left band
arduino-cli compile --upload -p PORT --fqbn Seeeduino:nrf52:xiaonRF52840Sense --build-property compiler.cpp.extra_flags=-DLEFT_BAND XIAOinterfaceAppTablet

# right band
arduino-cli compile --upload -p PORT --fqbn Seeeduino:nrf52:xiaonRF52840Sense XIAOinterfaceAppTablet
```

The motor taps once when the band restarts. Repeat with the other band. The command chooses left or right, not the band, so match it to the band's label.

### Step 2. Make sure the tablet app is current

```
cd tAI-Chi_app
bash ./tablet.sh
```

### Step 3. Record the missing sessions

In the app, with both bands on and connected, tap **● Record session**:

| Session | Type in Notes | Length | What to do |
| --- | --- | --- | --- |
| Still | `still` | 2+ min | Opening stance, then hold 4–5 different poses for 20–30 s each |
| Jerky, person A | `jerky` | 2+ min | The form's moves done stop-start, rushed, stiff or shaky |
| Jerky, person B | `jerky` | 2+ min | Same, different person or different kinds of mistake |

A second `still` session from another person is a bonus.

### Step 4. Copy the sessions to the laptop

```
cd tAI-Chi_app
bash ./tablet.sh pull
```

They land in `tAI-Chi-repo/recordings/`.

### Step 5. Train

From the `tAI-Chi-repo` folder. Include a `--label …=smooth` line for each existing session Jace confirms is good form, and leave out any he doesn't. If he approves all eight:

```
python3 train_smoothness.py \
  --label 2026-11-24_17-00-01_initial_collection=smooth \
  --label 2026-11-24_17-20-09_jace_s_collection_2=smooth \
  --label 2026-11-28_11-38-28_jace_s_collection_3=smooth \
  --label 2026-11-28_13-24-54_jace_s_collection_4=smooth \
  --label 2026-11-28_13-28-34_jace_s_collection_5=smooth \
  --label 2026-11-28_13-12-15_sister_s_collection=smooth \
  --label 2026-11-28_13-16-05_sister_s_collection_2=smooth \
  --label 2026-11-28_13-19-33_sister_s_collection_3=smooth
```

The new sessions need no `--label`: the word in their notes labels them. To see the results without saving a model, add `--dry-run`.

### Step 6. Read the results

The script prints three things.

**The sessions it used.** One line each, with its label and how many 2-second windows it produced. Check every session you expected is there and none says "skipped".

**Held-out accuracy and the confusion table.** For example, with made-up numbers:

```
  accuracy 87% on 412 windows
  rows = what it really was, columns = what the model said
             still  smooth   jerky
  still        118       2       0
  smooth         4     160      21
  jerky          0      26      81
```

Read the table row by row. The **diagonal** (still→still, smooth→smooth, jerky→jerky) is what it got right. Everything off the diagonal is a mistake, and it tells you *which* mistake. In this example, smooth and jerky are sometimes confused with each other, but still is almost never mixed up with anything. That pattern is normal: still versus moving is easy; smooth versus jerky is the hard part.

As a rough guide: above about 85% the model is useful in a demo; between 70% and 85% it works but will make visible mistakes; below that, more or better data is needed. A model that scores 100% on very little data usually means the test was too easy, not that the model is perfect.

**The band code check.** It should say `passed on 60 windows`. If it says **PARITY CHECK FAILED**, don't upload anything, and tell whoever last edited `smoothness.h` or `train_smoothness.py`.

If it all looks good, the script writes `XIAOinterfaceAppTablet/smoothness_model.h`.

### Step 7. Put the trained model on the bands

Repeat [step 1](#step-1-put-the-current-firmware-on-both-bands) for both bands. The model is now inside the firmware.

### Step 8. Check it live

Wear the bands with the app open and watch each card's **MOVEMENT** line:

1. Stand still → it should settle on **still** within about 2 seconds.
2. Do a few moves properly → **smooth**.
3. Do the same moves badly → **jerky**.

**Film this.** It is the evidence for the distinction, and a backup if the live demo misbehaves.

---

## Part 5. What needs to be done, and by whom

| # | Task | Who | Needs |
| --- | --- | --- | --- |
| 1 | Confirm which of the 8 existing sessions are good form (see questions below) | **Jace** | — |
| 2 | Record the `still` and `jerky` sessions ([step 3](#step-3-record-the-missing-sessions)) | **Jace + one more person** | bands with current firmware |
| 3 | Pull sessions, train, read the results ([steps 4–6](#step-4-copy-the-sessions-to-the-laptop)) | ShengYao | 1 and 2 |
| 4 | Upload the trained model to both bands ([step 7](#step-7-put-the-trained-model-on-the-bands)) | ShengYao | 3 |
| 5 | Live check and film it ([step 8](#step-8-check-it-live)) | anyone wearing the bands | 4 |
| 6 | Ask Guilin whether the pretrained MediaPipe pose model counts as "ML on the tablet" | Sachal | — |
| 7 | Put the held-out accuracy and the confusion table in the final report | Sachal | 3 |

Timing: the demo video is planned for Sunday and the final demonstration is on 10 December, so items 1 and 2 are the urgent ones.

### Questions for Jace

1. **Which sessions are good, smooth form?** Only two have notes saying so. `initial_collection` doesn't say who performed it.
2. **Are your sister's sessions smooth by your standard?** Measured by the features above, her movement changes about twice as abruptly as yours (the peak change in rotation is roughly double in all three sessions), and her first session's note says "a bit rusty". Labelling them `smooth` is fine if you're happy with them; the model's idea of smooth just becomes a little looser.
3. **Did `jace_s_collection_5` continue past move 29?** Its labels stop at 125 s in a 166 s session, so the script currently ignores the last 35 seconds.
4. **Are the first five times in `labels.csv` for collections 4 and 5 right?** Both files start with exactly the same five times (12, 17.2, 22.5, 28.7, 32.5 s), which looks like a copied template.

---

## Part 6. Limits and honest caveats

- **It classifies; it doesn't score.** The PRD's target, "detect smoothness that deviates by more than 10% from the expert reference", needs a smoothness *score* compared against the experts. The band gives a class with a confidence. Adding a score is possible because jerk is already computed on the band, but it's a separate piece of work.
- **It reacts in about half a second to 2 seconds, not under 100 ms.** Each decision looks at the last 2 seconds. That suits judging a flowing movement, but it doesn't meet the PRD's 100 ms feedback target for this part.
- **The decision is only displayed.** It doesn't change the coaching or trigger a vibration yet.
- **Its idea of "smooth" is whatever the smooth recordings were.** All of ours are experts, so a decent beginner may be called jerky. If that's too strict, add a good non-expert session labelled `smooth`.
- **20 readings a second.** Very fine tremor, faster than about 10 shakes per second, is not captured.
- **Band mounting.** If the recordings were made with the electronics mounted differently from the demo bands, the wrist may move the sensor differently. Guilin raised this; recording at least the `still` and `jerky` sessions on the final bands avoids it.
- **Not yet run on hardware with a trained model.** Everything builds and the pipeline has been tested end to end on made-up data, but nobody has seen a trained model run on a real band yet.

---

## Glossary

| Term | Meaning |
| --- | --- |
| **Class** | One of the possible answers: still, smooth, jerky |
| **Classification** | Choosing one class for each input |
| **Confidence** | How sure the model is of its answer, 0–100% |
| **Feature** | A summary number computed from raw sensor readings |
| **Held-out (test) data** | Data kept away from training, used only to measure accuracy honestly |
| **IMU** | The band's motion sensor: accelerometer (acceleration) and gyroscope (rotation speed) |
| **Inference** | Using a trained model on new data. On our bands, twice a second. |
| **Jerk** | How quickly acceleration changes; a standard measure of (un)smoothness |
| **Label** | The right answer attached to a training example |
| **Neural network** | A model made of layers of weighted sums with a squashing step between them |
| **On-device** | Running on the band itself rather than the tablet or laptop |
| **Overfitting** | Memorising the training examples instead of learning the general pattern |
| **Training** | Adjusting a model's weights until its answers match the labelled examples |
| **Weights** | The numbers training produces; they *are* the trained model |
| **Window** | A 2-second stretch of 40 readings; one decision is made per window |

---

## Troubleshooting

| Symptom | What to do |
| --- | --- |
| Card shows **not trained yet** | The band's firmware has no model. Train (step 5), then upload (step 7). |
| Card has no **MOVEMENT** line | The band runs older firmware. Upload the current sketch (step 1). |
| Script says "Not enough data for: …" | Record more of that class (step 3) and pull again (step 4). |
| Script says a session was "skipped: no label" | Its notes don't contain still / smooth / jerky. Add `--label SESSION=CLASS`, or `=skip` to leave it out on purpose. |
| Script says "no usable IMU data" | The bands weren't connected during that recording. Record it again. |
| **PARITY CHECK FAILED** | The band code and the script disagree. Don't upload; tell whoever last edited `smoothness.h` or `train_smoothness.py`. |
| `./tablet.sh: permission denied` | Run `bash ./tablet.sh` instead. |
| Build fails with "jlink executable … does not exist" | A background build process started by VS Code is using the wrong Java. In `tAI-Chi_app`, run `JAVA_HOME="/Applications/Android Studio.app/Contents/jbr/Contents/Home" bash ./gradlew --stop`, then try again. |
| Upload fails or the band's port disappears | Double-press the band's reset button quickly, run `arduino-cli board list` again, and upload to the new port. |
| The card says **jerky** right after the band buzzes | Shouldn't happen: the band ignores readings during and just after a buzz. If it does, tell ShengYao. |
