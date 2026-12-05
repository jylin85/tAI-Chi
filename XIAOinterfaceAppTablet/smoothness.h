// smoothness.h
// The on-band movement classifier: turns the last 2 seconds of IMU samples into 8 numbers
// ("features") and runs them through a small neural network (8 inputs -> hidden layer -> 3 classes).
// The network's weights are in smoothness_model.h, which train_smoothness.py writes after training
// on recorded sessions.
//
// Plain C++ with no Arduino calls, so train_smoothness.py can also compile it on the computer and
// check that the band computes exactly what the training script computed.
//
// train_smoothness.py computes the same features in Python (features() there). If you change one,
// change the other, then retrain. The script's parity check fails if they disagree.
#pragma once
#include <math.h>
#include <stdint.h>
#include "smoothness_model.h"

#define SM_RATE_HZ   20     // IMU samples per second (SAMPLE_INTERVAL_MS = 50 in the sketch)
#define SM_WINDOW    40     // samples per decision: 2 seconds
#define SM_HOP       10     // a new decision every 10 samples: twice a second
#define SM_FEATURES  8
#define SM_CLASSES   3      // 0 = still, 1 = smooth, 2 = jerky (same order as CLASSES in train_smoothness.py)
#define SM_NONE      255    // no decision: no trained model, or not enough clean samples yet

// w: SM_WINDOW samples, oldest first, as sent to the tablet: ax, ay, az in milli-g; gx, gy, gz in
// tenths of a degree per second. Every feature ignores which way the band is turned on the wrist.
static inline void smFeatures(const int16_t w[][6], float out[SM_FEATURES]) {
  float gm[SM_WINDOW], am[SM_WINDOW];     // rotation speed (deg/s) and size of the acceleration (g)
  float gSum = 0, gMax = 0, aSum = 0;
  float dgSum = 0, dgMax = 0;             // change of rotation between samples (deg/s per second)
  float daSum = 0, daMax = 0;             // change of acceleration between samples (g per second)
  for (int i = 0; i < SM_WINDOW; i++) {
    float a[3], g[3];
    for (int k = 0; k < 3; k++) { a[k] = w[i][k] / 1000.0f; g[k] = w[i][3 + k] / 10.0f; }
    gm[i] = sqrtf(g[0] * g[0] + g[1] * g[1] + g[2] * g[2]);
    am[i] = sqrtf(a[0] * a[0] + a[1] * a[1] + a[2] * a[2]);
    gSum += gm[i]; if (gm[i] > gMax) gMax = gm[i];
    aSum += am[i];
    if (i > 0) {
      float dg = 0, da = 0;
      for (int k = 0; k < 3; k++) {
        float x = (w[i][3 + k] - w[i - 1][3 + k]) / 10.0f;   dg += x * x;
        float y = (w[i][k] - w[i - 1][k]) / 1000.0f;         da += y * y;
      }
      dg = sqrtf(dg) * SM_RATE_HZ; da = sqrtf(da) * SM_RATE_HZ;
      dgSum += dg; if (dg > dgMax) dgMax = dg;
      daSum += da; if (da > daMax) daMax = da;
    }
  }
  const float n = SM_WINDOW, d = SM_WINDOW - 1;
  float gMean = gSum / n, aMean = aSum / n;
  // Spread around the mean, summed as differences: "mean of squares minus square of mean" loses
  // the tiny spread of a still band (about 0.004 g on top of 1 g) to rounding.
  float gVar = 0, aVar = 0;
  for (int i = 0; i < SM_WINDOW; i++) {
    gVar += (gm[i] - gMean) * (gm[i] - gMean);
    aVar += (am[i] - aMean) * (am[i] - aMean);
  }
  float raw[SM_FEATURES] = {
    gMean, sqrtf(gVar / n), gMax,
    dgSum / d, dgMax,
    daSum / d, daMax,
    sqrtf(aVar / n) * 100.0f,
  };
  // log(1 + x) squeezes the huge range (a still band reads about 1, a fast swing hundreds) and lets
  // the network compare features as ratios, e.g. "how sudden for how fast".
  for (int f = 0; f < SM_FEATURES; f++) out[f] = logf(1.0f + raw[f]);
}

// Runs the network. Returns the most likely class and writes its probability (0..1) to *confidence.
// Returns SM_NONE if smoothness_model.h holds no trained model.
static inline uint8_t smClassify(const float feat[SM_FEATURES], float* confidence) {
#if SM_TRAINED
  float h[SM_HIDDEN];
  for (int j = 0; j < SM_HIDDEN; j++) {
    float s = SM_B1[j];
    for (int f = 0; f < SM_FEATURES; f++) s += SM_W1[j][f] * ((feat[f] - SM_MEAN[f]) / SM_STD[f]);
    h[j] = tanhf(s);
  }
  float z[SM_CLASSES], zMax = -1e30f;
  uint8_t best = 0;
  for (int c = 0; c < SM_CLASSES; c++) {
    float s = SM_B2[c];
    for (int j = 0; j < SM_HIDDEN; j++) s += SM_W2[c][j] * h[j];
    z[c] = s;
    if (s > zMax) { zMax = s; best = (uint8_t)c; }
  }
  float sum = 0;
  for (int c = 0; c < SM_CLASSES; c++) sum += expf(z[c] - zMax);
  *confidence = 1.0f / sum;
  return best;
#else
  (void)feat;
  *confidence = 0;
  return SM_NONE;
#endif
}
