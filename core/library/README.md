# Skills library

Everything the Skills library screen (#library) can install. Each file works on its own in Claude Code, and as an upload
or a paste in Claude, ChatGPT or Gemini.

| Folder | What is in it |
|---|---|
| `workflows/<id>/SKILL.md` | A whole job in order. Each step opens one skill or prompt. |
| `agents/<id>.md` | A specialist with a job list, rules and the skills it uses. |
| `skills/<id>/SKILL.md` | One job, start to finish: what you give, the steps, what you get. |
| `prompts/<id>.txt` | Text to paste, with blanks to fill in. |
| `catalog.json` | The shelves, and a title, description, inputs and outputs for every item. |

Use them and change them freely in your own business. Please do not resell them.

## Add one

1. Write the file in the right folder. Keep to one job, plain words, real facts only, and a clear stop before anything is
   sent, published, spent or deleted.
2. Add its entry to `catalog.json` (copy an entry of the same type and change it).
3. Run `pytest core/test/test_skills_library.py`.

## Your own skills

Skills you bought or wrote for one brand do not belong here. This repository is public. Add their folder in
Skills library > My skills. The app reads them from your computer and nothing is copied into this project.

## Example pictures

The pictures in `core/console/ui/library/` were made with AI for a real brand, Grüns, so you can see what finished work
looks like. Grüns did not make, pay for or approve them. The agent portraits are our own.
