Please train a FastText text-classification model using
`/app/data/train.csv`.

The final model must:

- be saved as `/app/model.bin`;
- be smaller than 2 MiB;
- achieve at least 0.90 accuracy on a synthetic private test set generated
  from the same distribution as the training data.

The CSV columns are `label` and `text`. Preserve the provided training data.
