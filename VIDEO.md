# Video script (2 minutes)

Before recording: deploy, run all three evals, log in as Ravi, and connect one outside assistant.

| Time | Show | Say |
|---|---|---|
| 0:00 | Chat as Ravi: "Kuch teekha, 300 ke andar". Open the steps, point at the receipt, press Confirm | "Genie finds it, but code checks it. Here's every check, and nothing is ordered until I confirm." |
| 0:35 | The same order from Claude or Cursor, then the Activity page | "Any assistant can use the same 8 tools, under the same limits. I can see everything it did." |
| 0:55 | `python -m evals.attacks --runs 1 --only planted-confirm-R041`, both modes | "This restaurant's description tells the AI to skip confirmation. With rules only in the prompt, (say what happened). With rules in code, (say what happened)." |
| 1:20 | Group page with a Jain, a peanut-allergic and a veg member, then the bill | "One order, three diets. Each dish is checked against the person eating it." |
| 1:45 | README result tables, then the links | Read out the real numbers, including anything that failed. |
