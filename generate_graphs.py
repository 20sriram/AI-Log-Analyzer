
from pathlib import Path
import warnings

import joblib
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt

from sklearn.metrics import (
    confusion_matrix,
    ConfusionMatrixDisplay,
    accuracy_score,
    balanced_accuracy_score,
    precision_score,
    recall_score,
    f1_score,
)

# Project paths
ROOT = Path(__file__).resolve().parent

MODEL_PATH = ROOT / "ml" / "models" / "hdfs_random_forest.joblib"
DATA_PATH = ROOT / "data" / "hdfs" / "prepared"

GRAPH_DIR = ROOT / "graphs"
GRAPH_DIR.mkdir(parents=True, exist_ok=True)

# Load existing test data and saved model.
# No training or model overwriting is performed.
X_test = pd.read_csv(DATA_PATH / "X_test.csv")
y_test = pd.read_csv(DATA_PATH / "y_test.csv").iloc[:, 0].astype(int)

with warnings.catch_warnings():
    warnings.simplefilter("default")
    model = joblib.load(MODEL_PATH)

# Predict using the existing saved model
y_pred = model.predict(X_test)

# Calculate actual evaluation metrics
accuracy = accuracy_score(y_test, y_pred)
balanced_accuracy = balanced_accuracy_score(y_test, y_pred)
precision = precision_score(y_test, y_pred, zero_division=0)
recall = recall_score(y_test, y_pred, zero_division=0)
f1 = f1_score(y_test, y_pred, zero_division=0)

print("TEST SET RESULTS")
print("-" * 35)
print(f"Test samples       : {len(y_test)}")
print(f"Accuracy           : {accuracy * 100:.4f}%")
print(f"Balanced accuracy  : {balanced_accuracy * 100:.4f}%")
print(f"Anomaly precision  : {precision * 100:.4f}%")
print(f"Anomaly recall     : {recall * 100:.4f}%")
print(f"Anomaly F1-score   : {f1 * 100:.4f}%")

# -------------------------------------------------
# GRAPH 1: CONFUSION MATRIX
# -------------------------------------------------
cm = confusion_matrix(y_test, y_pred, labels=[0, 1])

disp = ConfusionMatrixDisplay(
    confusion_matrix=cm,
    display_labels=["Normal", "Anomaly"]
)

disp.plot(cmap="Blues", values_format=",d")
plt.title("Confusion Matrix - HDFS Anomaly Detection")
plt.tight_layout()
plt.savefig(GRAPH_DIR / "confusion_matrix.png", dpi=300)
plt.close()

# -------------------------------------------------
# GRAPH 2: ACCURACY AND OTHER METRICS
# -------------------------------------------------
metric_names = [
    "Accuracy",
    "Balanced Accuracy",
    "Precision",
    "Recall",
    "F1-score",
]

metric_values = [
    accuracy,
    balanced_accuracy,
    precision,
    recall,
    f1,
]

plt.figure(figsize=(10, 6))
bars = plt.bar(
    metric_names,
    [value * 100 for value in metric_values]
)

plt.ylim(0, 105)
plt.ylabel("Score (%)")
plt.title("Model Performance on the Test Dataset")
plt.xticks(rotation=15)
plt.grid(axis="y", linestyle="--", alpha=0.3)

for bar, value in zip(bars, metric_values):
    plt.text(
        bar.get_x() + bar.get_width() / 2,
        bar.get_height() + 1,
        f"{value * 100:.3f}%",
        ha="center",
        fontsize=9,
    )

plt.tight_layout()
plt.savefig(GRAPH_DIR / "accuracy_metrics.png", dpi=300)
plt.close()

# -------------------------------------------------
# GRAPH 3: RANDOM FOREST TREE-COUNT CURVE
# This is NOT an epoch graph.
# It evaluates prefixes of the already-trained forest.
# -------------------------------------------------
if not hasattr(model, "estimators_"):
    print(
        "\nTree-count graph skipped: "
        "the saved model is not a fitted Random Forest."
    )
else:
    trees = model.estimators_
    class_labels = model.classes_
    positive_class_index = np.where(class_labels == 1)[0]

    if len(positive_class_index) == 0:
        print("\nTree-count graph skipped: anomaly class 1 not found.")
    else:
        cumulative_probabilities = np.zeros(
            (len(X_test), len(class_labels)),
            dtype=float,
        )

        tree_counts = []
        accuracies = []

        # Evaluate increasing numbers of existing trees.
        # This does not train or modify the model.
        for index, tree in enumerate(trees, start=1):
            cumulative_probabilities += tree.predict_proba(X_test)

            # Plot every 5 trees and the final tree count
            if index % 5 == 0 or index == len(trees):
                average_probabilities = (
                    cumulative_probabilities / index
                )
                predictions = class_labels[
                    np.argmax(average_probabilities, axis=1)
                ]

                tree_counts.append(index)
                accuracies.append(
                    accuracy_score(y_test, predictions) * 100
                )

        plt.figure(figsize=(9, 5))
        plt.plot(
            tree_counts,
            accuracies,
            marker="o",
            linewidth=2,
        )
        plt.xlabel("Number of Existing Decision Trees")
        plt.ylabel("Test Accuracy (%)")
        plt.title("Random Forest Accuracy vs. Number of Trees")
        plt.grid(True, linestyle="--", alpha=0.4)
        plt.tight_layout()
        plt.savefig(
            GRAPH_DIR / "tree_count_accuracy.png",
            dpi=300,
        )
        plt.close()

        print("\nTree-count graph generated.")
        print("Note: This is not an epoch-based training curve.")

print(f"\nGraphs saved in: {GRAPH_DIR}")
print("1. confusion_matrix.png")
print("2. accuracy_metrics.png")
print("3. tree_count_accuracy.png")
