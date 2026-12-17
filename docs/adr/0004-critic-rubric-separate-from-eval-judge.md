# The loop's critic is separate from the eval judge

Inside the loop, convergence is decided only by the critic's rubric score (plus plateau and budget stops). The independent judge model and CLIP similarity are used only in evals, never to steer the loop. If the loop optimized against the eval metric, eval scores would rise without the assets getting better, so this split is deliberate. Do not "improve" the loop by feeding it the judge.
