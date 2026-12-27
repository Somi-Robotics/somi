# Offline policy candidates

Run one pass of Q-learning over an explicit batch.

```bash
somi plugin run rl train --args '{"transitions":[{"state":"held","action":"place","reward":1,"next_state":null}]}'
```

To plan from this result, pass its Q table and observations to the dream service.

```bash
somi plugin run dream plan --args '{"q":{"held":{"place":0.5}},"transitions":[{"state":"held","action":"place","reward":1,"next_state":null}],"seed":42,"steps":8,"horizon":2}'
```

Use up to 4096 transitions, 64 actions per state and 1 MiB per request. Labels use ASCII letters, digits, dots, underscores and hyphens. A null successor ends an episode. Include actions for every other successor. Both services default to a learning rate of 0.5 and discount of 0.95. Planning samples recorded outcomes for each observed state and action pair. Its horizon is bounded to 16 and its total budget to 4096 simulated updates. Unsupported transitions cannot be inferred.

The services share no implicit state. Their action labels are data. No network, model, background scheduling, robot commands, automatic approval or policy activation is involved. The host records invocation metadata in the workspace audit.

## Relay comparison

`somi demo run relay_learning` measures four onboard cameras on two runs of the same route with different sampling offsets. Each run has 40 frames per camera. A hit requires a tray position error below 20 mm. The state contains the time bin and previous camera. Switching costs 0.15 points, starting from the left loading camera. The reported score sums undiscounted hits minus switching costs. Earlier camera choices do not affect vehicle motion.

The comparison includes fixed cameras, one chronological training pass, 4096 extra chronological replay updates, one backward pass and 4096 empirical planning updates. The experiment tests timing sensitivity on a known route. It does not establish performance on unfamiliar routes or safe online control.
