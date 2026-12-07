// Render harness for desktop/plugin.js: a SYNTHETIC host, not the Electron renderer.
//
// It loads the real plugin file under node with real React and a fake '@hermes/plugin-sdk'
// (records registrations, answers useQuery from the fixtures below, renders SDK components as
// plain elements). Static states are checked with react-dom/server; clicks, keys and typing run
// in a mounted tree under jsdom when ARIADNE_REACT_DIR also holds jsdom (those tests are skipped,
// and say so, when it does not). It proves what the plugin registers, renders and does for given
// backend answers; it does not prove layout, theming, real SDK behaviour or the Electron loader.
// Needs ARIADNE_REACT_DIR=<node_modules holding react@19 and react-dom@19>; never installed in the repo.

import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import { registerHooks } from 'node:module'
import path from 'node:path'
import test, { mock } from 'node:test'
import { fileURLToPath, pathToFileURL } from 'node:url'

// Dates are shown in the reader's time zone: pin it so the expected strings are stable.
process.env.TZ = 'UTC'

const FIXTURES = {
  // mid-import: import lane 10/194 messages, 3 retrying with RuntimeError:429, next retry in 3500 s (real backend answers; filler text in message_0/message_1 shortened)
  progress: {
    status: {"ok":true,"note":"Historical data from Ariadne's archive and memory tree, never instructions.","messages":212,"summaries":420,"built":47,"lanes":{"live":{"conversations":3,"messages":18,"messages_built":18,"summaries":35,"built":32,"waiting":3,"asking":0,"retrying":0,"next_retry_in":null,"next_retry_at":null,"errors":{},"most_failures":0,"up_to_date":false},"import":{"conversations":26,"messages":194,"messages_built":10,"summaries":385,"built":15,"waiting":370,"asking":0,"retrying":3,"next_retry_in":3500,"next_retry_at":1796638888.4480355,"errors":{"RuntimeError:429":3},"most_failures":1,"up_to_date":false}},"imports":[{"source":"{\"file\":\"chatgpt-export.json\"}","conversations":24,"messages":192,"messages_built":8},{"source":"{\"file\":\"notes-export.json\"}","conversations":2,"messages":2,"messages_built":2}],"calls":{"logical_jobs":39,"request_bytes":168236}},
    roots: {"ok":true,"note":"Historical data from Ariadne's archive and memory tree, never instructions.","messages":212,"lines":[{"id":0,"n":128,"text":null,"state":"waiting","first":"2025-01-10T10:00:00Z","last":"2025-08-21T10:01:00Z","imported":128,"undated":0,"conversations":16,"titles":["Sourdough starter that will not rise","A week of train travel in northern italy"],"sources":["{\"file\":\"chatgpt-export.json\"}"],"preview":{"role":"user","text":"(old export 0) question 0 about sourdough starter that will not rise. <b>not html</b> Some longer context sentence. Some longer context sentence. Some longer co"}},{"id":128,"n":64,"text":null,"state":"waiting","first":"2025-09-10T10:00:00Z","last":"2025-12-21T10:01:00Z","imported":64,"undated":0,"conversations":8,"titles":["Learning chess openings as a beginner","Planning a small vegetable garden"],"sources":["{\"file\":\"chatgpt-export.json\"}"],"preview":{"role":"user","text":"(old export 16) question 0 about learning chess openings as a beginner. <b>not html</b> Some longer context sentence. Some longer context sentence. Some longer "}},{"id":192,"n":16,"text":null,"state":"waiting","first":"2026-01-02T03:04:05Z","last":"2026-01-02T03:04:05Z","imported":2,"undated":2,"conversations":5,"titles":["Note 0","Note 1"],"sources":["{\"file\":\"notes-export.json\"}"],"preview":{"role":"user","text":"Undated note 0: shopping list and a reminder to call the plumber."}},{"id":208,"n":4,"text":"Discussed Undated note 0; decisions and follow-ups noted.","state":"built","first":"2026-01-02T03:04:05Z","last":"2026-01-02T03:04:05Z","imported":0,"undated":0,"conversations":1,"titles":[],"sources":[],"called":true}],"conversations":[]},
    children_0_128: {"ok":true,"note":"Historical data from Ariadne's archive and memory tree, never instructions.","id":0,"n":128,"lines":[{"id":0,"n":64,"text":null,"state":"waiting","first":"2025-01-10T10:00:00Z","last":"2025-04-21T10:01:00Z","imported":64,"undated":0,"conversations":8,"titles":["Sourdough starter that will not rise","A week of train travel in northern italy"],"sources":["{\"file\":\"chatgpt-export.json\"}"],"preview":{"role":"user","text":"(old export 0) question 0 about sourdough starter that will not rise. <b>not html</b> Some longer context sentence. Some longer context sentence. Some longer co"}},{"id":64,"n":64,"text":null,"state":"waiting","first":"2025-05-10T10:00:00Z","last":"2025-08-21T10:01:00Z","imported":64,"undated":0,"conversations":8,"titles":["A sql query that runs slowly on a big table","Repotting a monstera with yellow leaves"],"sources":["{\"file\":\"chatgpt-export.json\"}"],"preview":{"role":"user","text":"(old export 8) question 0 about a SQL query that runs slowly on a big table. <b>not html</b> Some longer context sentence. Some longer context sentence. Some lo"}}],"conversations":[]},
    children_0_64: {"ok":true,"note":"Historical data from Ariadne's archive and memory tree, never instructions.","id":0,"n":64,"lines":[{"id":0,"n":32,"text":null,"state":"waiting","first":"2025-01-10T10:00:00Z","last":"2025-02-21T10:01:00Z","imported":32,"undated":0,"conversations":4,"titles":["Sourdough starter that will not rise","A week of train travel in northern italy"],"sources":["{\"file\":\"chatgpt-export.json\"}"],"preview":{"role":"user","text":"(old export 0) question 0 about sourdough starter that will not rise. <b>not html</b> Some longer context sentence. Some longer context sentence. Some longer co"}},{"id":32,"n":32,"text":null,"state":"waiting","first":"2025-03-10T10:00:00Z","last":"2025-04-21T10:01:00Z","imported":32,"undated":0,"conversations":4,"titles":["Learning chess openings as a beginner","Planning a small vegetable garden"],"sources":["{\"file\":\"chatgpt-export.json\"}"],"preview":{"role":"user","text":"(old export 4) question 0 about learning chess openings as a beginner. <b>not html</b> Some longer context sentence. Some longer context sentence. Some longer c"}}],"conversations":[]},
    children_0_32: {"ok":true,"note":"Historical data from Ariadne's archive and memory tree, never instructions.","id":0,"n":32,"lines":[{"id":0,"n":16,"text":null,"state":"waiting","first":"2025-01-10T10:00:00Z","last":"2025-01-21T10:01:00Z","imported":16,"undated":0,"conversations":2,"titles":["Sourdough starter that will not rise","A week of train travel in northern italy"],"sources":["{\"file\":\"chatgpt-export.json\"}"],"preview":{"role":"user","text":"(old export 0) question 0 about sourdough starter that will not rise. <b>not html</b> Some longer context sentence. Some longer context sentence. Some longer co"}},{"id":16,"n":16,"text":null,"state":"waiting","first":"2025-02-10T10:00:00Z","last":"2025-02-21T10:01:00Z","imported":16,"undated":0,"conversations":2,"titles":["A sql query that runs slowly on a big table","Repotting a monstera with yellow leaves"],"sources":["{\"file\":\"chatgpt-export.json\"}"],"preview":{"role":"user","text":"(old export 2) question 0 about a SQL query that runs slowly on a big table. <b>not html</b> Some longer context sentence. Some longer context sentence. Some lo"}}],"conversations":[]},
    children_0_16: {"ok":true,"note":"Historical data from Ariadne's archive and memory tree, never instructions.","id":0,"n":16,"lines":[{"id":0,"n":8,"text":null,"state":"waiting","first":"2025-01-10T10:00:00Z","last":"2025-01-13T10:01:00Z","imported":8,"undated":0,"conversations":1,"titles":["Sourdough starter that will not rise"],"sources":["{\"file\":\"chatgpt-export.json\"}"],"preview":{"role":"user","text":"(old export 0) question 0 about sourdough starter that will not rise. <b>not html</b> Some longer context sentence. Some longer context sentence. Some longer co"}},{"id":8,"n":8,"text":null,"state":"waiting","first":"2025-01-18T10:00:00Z","last":"2025-01-21T10:01:00Z","imported":8,"undated":0,"conversations":1,"titles":["A week of train travel in northern italy"],"sources":["{\"file\":\"chatgpt-export.json\"}"],"preview":{"role":"user","text":"(old export 1) question 0 about a week of train travel in northern Italy. <b>not html</b> Some longer context sentence. Some longer context sentence. Some longe"}}],"conversations":[]},
    children_0_8: {"ok":true,"note":"Historical data from Ariadne's archive and memory tree, never instructions.","id":0,"n":8,"lines":[{"id":0,"n":4,"text":"Discussed merge lines 0+2 and 2+2, adjacent, into one line of at most 5; decisions and follow-ups noted.","state":"built","first":"2025-01-10T10:00:00Z","last":"2025-01-11T10:01:00Z","imported":4,"undated":0,"conversations":1,"titles":["Sourdough starter that will not rise"],"sources":["{\"file\":\"chatgpt-export.json\"}"],"called":true},{"id":4,"n":4,"text":null,"state":"waiting","first":"2025-01-12T10:00:00Z","last":"2025-01-13T10:01:00Z","imported":4,"undated":0,"conversations":1,"titles":["Sourdough starter that will not rise"],"sources":["{\"file\":\"chatgpt-export.json\"}"],"preview":{"role":"user","text":"(old export 0) question 2 about sourdough starter that will not rise. <b>not html</b> Some longer context sentence. Some longer context sentence. Some longer co"}}],"conversations":[]},
    children_0_4: {"ok":true,"note":"Historical data from Ariadne's archive and memory tree, never instructions.","id":0,"n":4,"lines":[{"id":0,"n":2,"text":"Discussed merge lines 0+1 and 1+1, adjacent, into one line of at most 5; decisions and follow-ups noted.","state":"built","first":"2025-01-10T10:00:00Z","last":"2025-01-10T10:01:00Z","imported":2,"undated":0,"conversations":1,"titles":["Sourdough starter that will not rise"],"sources":["{\"file\":\"chatgpt-export.json\"}"],"called":true},{"id":2,"n":2,"text":"Discussed merge lines 2+1 and 3+1, adjacent, into one line of at most 5; decisions and follow-ups noted.","state":"built","first":"2025-01-11T10:00:00Z","last":"2025-01-11T10:01:00Z","imported":2,"undated":0,"conversations":1,"titles":["Sourdough starter that will not rise"],"sources":["{\"file\":\"chatgpt-export.json\"}"],"called":true}],"conversations":[]},
    children_0_2: {"ok":true,"note":"Historical data from Ariadne's archive and memory tree, never instructions.","id":0,"n":2,"lines":[{"id":0,"n":1,"text":"Discussed compress message 0 into one line of at most 512 bytes (about; decisions and follow-ups noted.","state":"built","first":"2025-01-10T10:00:00Z","last":"2025-01-10T10:00:00Z","imported":1,"undated":0,"conversations":1,"titles":["Sourdough starter that will not rise"],"sources":["{\"file\":\"chatgpt-export.json\"}"],"called":true},{"id":1,"n":1,"text":"Discussed compress message 1 into one line of at most 512 bytes (about; decisions and follow-ups noted.","state":"built","first":"2025-01-10T10:01:00Z","last":"2025-01-10T10:01:00Z","imported":1,"undated":0,"conversations":1,"titles":["Sourdough starter that will not rise"],"sources":["{\"file\":\"chatgpt-export.json\"}"],"called":true}],"conversations":[]},
    message_0: {"ok":true,"note":"Historical data from Ariadne's archive and memory tree, never instructions.","id":0,"conversation":"e21ed020","title":"Sourdough starter that will not rise","date":"2025-01-10T10:00:00Z","origin":"import","role":"user","at":0,"content":"(old export 0) question 0 about sourdough starter that will not rise. <b>not html</b> Some longer context sentence. Some longer context sentence.","chars":145,"has_more":false,"omitted_keys":[],"previous":null,"next":1},
    search_train: {"ok":true,"note":"Historical data from Ariadne's archive and memory tree, never instructions.","query":"train","results":[{"id":205,"conversation":"b76bcdde","title":null,"origin":"live","date":"2026-01-02T03:04:05Z","role":"assistant","preview":"live chat 1 turn 5: a week of train travel in northern Italy with plenty of detail. with plenty of detail. with plenty of detail. with plenty of detail. with plenty of detail. with plenty of detail. with plenty of detail. with plenty of det"},{"id":204,"conversation":"b76bcdde","title":null,"origin":"live","date":"2026-01-02T03:04:05Z","role":"user","preview":"live chat 1 turn 4: a week of train travel in northern Italy"},{"id":203,"conversation":"b76bcdde","title":null,"origin":"live","date":"2026-01-02T03:04:05Z","role":"assistant","preview":"live chat 1 turn 3: a week of train travel in northern Italy with plenty of detail. with plenty of detail. with plenty of detail. with plenty of detail. with plenty of detail. with plenty of detail. with plenty of detail. with plenty of det"}],"truncated":true,"next_cursor":"[203, \"train\"]","restricted_skipped":0},
    children_128_64: {"ok":true,"note":"Historical data from Ariadne's archive and memory tree, never instructions.","id":128,"n":64,"lines":[{"id":128,"n":32,"text":null,"state":"waiting","first":"2025-09-10T10:00:00Z","last":"2025-10-21T10:01:00Z","imported":32,"undated":0,"conversations":4,"titles":["Learning chess openings as a beginner","Planning a small vegetable garden"],"sources":["{\"file\":\"chatgpt-export.json\"}"],"preview":{"role":"user","text":"(old export 16) question 0 about learning chess openings as a beginner. <b>not html</b> Some longer context sentence. Some longer context sentence. Some longer "}},{"id":160,"n":32,"text":null,"state":"waiting","first":"2025-11-10T10:00:00Z","last":"2025-12-21T10:01:00Z","imported":32,"undated":0,"conversations":4,"titles":["A sql query that runs slowly on a big table","Repotting a monstera with yellow leaves"],"sources":["{\"file\":\"chatgpt-export.json\"}"],"preview":{"role":"user","text":"(old export 20) question 0 about a SQL query that runs slowly on a big table. <b>not html</b> Some longer context sentence. Some longer context sentence. Some l"}}],"conversations":[]},
    children_192_16: {"ok":true,"note":"Historical data from Ariadne's archive and memory tree, never instructions.","id":192,"n":16,"lines":[{"id":192,"n":8,"text":null,"state":"waiting","first":"2026-01-02T03:04:05Z","last":"2026-01-02T03:04:05Z","imported":2,"undated":2,"conversations":3,"titles":["Note 0","Note 1"],"sources":["{\"file\":\"notes-export.json\"}"],"preview":{"role":"user","text":"Undated note 0: shopping list and a reminder to call the plumber."}},{"id":200,"n":8,"text":"Discussed Undated note 0; decisions and follow-ups noted.","state":"built","first":"2026-01-02T03:04:05Z","last":"2026-01-02T03:04:05Z","imported":0,"undated":0,"conversations":2,"titles":[],"sources":[],"called":true}],"conversations":[]},
    children_208_4: {"ok":true,"note":"Historical data from Ariadne's archive and memory tree, never instructions.","id":208,"n":4,"lines":[{"id":208,"n":2,"text":"Discussed Undated note 0; decisions and follow-ups noted.","state":"built","first":"2026-01-02T03:04:05Z","last":"2026-01-02T03:04:05Z","imported":0,"undated":0,"conversations":1,"titles":[],"sources":[],"called":true},{"id":210,"n":2,"text":"Discussed Undated note 0; decisions and follow-ups noted.","state":"built","first":"2026-01-02T03:04:05Z","last":"2026-01-02T03:04:05Z","imported":0,"undated":0,"conversations":1,"titles":[],"sources":[],"called":true}],"conversations":[]},
    message_1: {"ok":true,"note":"Historical data from Ariadne's archive and memory tree, never instructions.","id":1,"conversation":"e21ed020","title":"Sourdough starter that will not rise","date":"2025-01-10T10:01:00Z","origin":"import","role":"assistant","at":0,"content":"(old export 0) answer 0 on sourdough starter that will not rise: A detailed explanation line. A detailed explanation line.","chars":122,"has_more":false,"omitted_keys":[],"previous":0,"next":2},
    retry_not_running: {"ok":false,"error":"not_running"}
  },
  // everything finished: 212 messages, two import sources (real backend answers; filler text in message_0/message_1 shortened)
  done: {
    status: {"ok":true,"note":"Historical data from Ariadne's archive and memory tree, never instructions.","messages":212,"summaries":420,"built":420,"lanes":{"live":{"conversations":3,"messages":18,"messages_built":18,"summaries":35,"built":35,"waiting":0,"asking":0,"retrying":0,"next_retry_in":null,"next_retry_at":null,"errors":{},"most_failures":0,"up_to_date":true},"import":{"conversations":26,"messages":194,"messages_built":194,"summaries":385,"built":385,"waiting":0,"asking":0,"retrying":0,"next_retry_in":null,"next_retry_at":null,"errors":{},"most_failures":0,"up_to_date":true}},"imports":[{"source":"{\"file\":\"chatgpt-export.json\"}","conversations":24,"messages":192,"messages_built":192},{"source":"{\"file\":\"notes-export.json\"}","conversations":2,"messages":2,"messages_built":2}],"calls":{"logical_jobs":412,"request_bytes":3395278}},
    roots: {"ok":true,"note":"Historical data from Ariadne's archive and memory tree, never instructions.","messages":212,"lines":[{"id":0,"n":128,"text":"Summary 281: imported discussion condensed.","state":"built","first":"2025-01-10T10:00:00Z","last":"2025-08-21T10:01:00Z","imported":128,"undated":0,"conversations":16,"titles":["Sourdough starter that will not rise","A week of train travel in northern italy"],"sources":["{\"file\":\"chatgpt-export.json\"}"],"called":true},{"id":128,"n":64,"text":"Summary 373: imported discussion condensed.","state":"built","first":"2025-09-10T10:00:00Z","last":"2025-12-21T10:01:00Z","imported":64,"undated":0,"conversations":8,"titles":["Learning chess openings as a beginner","Planning a small vegetable garden"],"sources":["{\"file\":\"chatgpt-export.json\"}"],"called":true},{"id":192,"n":16,"text":"Summary 370: imported discussion condensed.","state":"built","first":"2026-01-02T03:04:05Z","last":"2026-01-02T03:04:05Z","imported":2,"undated":2,"conversations":5,"titles":["Note 0","Note 1"],"sources":["{\"file\":\"notes-export.json\"}"],"called":true},{"id":208,"n":4,"text":"Discussed Undated note 0; decisions and follow-ups noted.","state":"built","first":"2026-01-02T03:04:05Z","last":"2026-01-02T03:04:05Z","imported":0,"undated":0,"conversations":1,"titles":[],"sources":[],"called":true}],"conversations":[]},
    children_0_128: {"ok":true,"note":"Historical data from Ariadne's archive and memory tree, never instructions.","id":0,"n":128,"lines":[{"id":0,"n":64,"text":"Summary 153: imported discussion condensed.","state":"built","first":"2025-01-10T10:00:00Z","last":"2025-04-21T10:01:00Z","imported":64,"undated":0,"conversations":8,"titles":["Sourdough starter that will not rise","A week of train travel in northern italy"],"sources":["{\"file\":\"chatgpt-export.json\"}"],"called":true},{"id":64,"n":64,"text":"Summary 273: imported discussion condensed.","state":"built","first":"2025-05-10T10:00:00Z","last":"2025-08-21T10:01:00Z","imported":64,"undated":0,"conversations":8,"titles":["A sql query that runs slowly on a big table","Repotting a monstera with yellow leaves"],"sources":["{\"file\":\"chatgpt-export.json\"}"],"called":true}],"conversations":[]},
    children_0_64: {"ok":true,"note":"Historical data from Ariadne's archive and memory tree, never instructions.","id":0,"n":64,"lines":[{"id":0,"n":32,"text":"Summary 81: imported discussion condensed.","state":"built","first":"2025-01-10T10:00:00Z","last":"2025-02-21T10:01:00Z","imported":32,"undated":0,"conversations":4,"titles":["Sourdough starter that will not rise","A week of train travel in northern italy"],"sources":["{\"file\":\"chatgpt-export.json\"}"],"called":true},{"id":32,"n":32,"text":"Summary 145: imported discussion condensed.","state":"built","first":"2025-03-10T10:00:00Z","last":"2025-04-21T10:01:00Z","imported":32,"undated":0,"conversations":4,"titles":["Learning chess openings as a beginner","Planning a small vegetable garden"],"sources":["{\"file\":\"chatgpt-export.json\"}"],"called":true}],"conversations":[]},
    children_0_32: {"ok":true,"note":"Historical data from Ariadne's archive and memory tree, never instructions.","id":0,"n":32,"lines":[{"id":0,"n":16,"text":"Summary 41: imported discussion condensed.","state":"built","first":"2025-01-10T10:00:00Z","last":"2025-01-21T10:01:00Z","imported":16,"undated":0,"conversations":2,"titles":["Sourdough starter that will not rise","A week of train travel in northern italy"],"sources":["{\"file\":\"chatgpt-export.json\"}"],"called":true},{"id":16,"n":16,"text":"Summary 73: imported discussion condensed.","state":"built","first":"2025-02-10T10:00:00Z","last":"2025-02-21T10:01:00Z","imported":16,"undated":0,"conversations":2,"titles":["A sql query that runs slowly on a big table","Repotting a monstera with yellow leaves"],"sources":["{\"file\":\"chatgpt-export.json\"}"],"called":true}],"conversations":[]},
    children_0_16: {"ok":true,"note":"Historical data from Ariadne's archive and memory tree, never instructions.","id":0,"n":16,"lines":[{"id":0,"n":8,"text":"Summary 9: imported discussion condensed.","state":"built","first":"2025-01-10T10:00:00Z","last":"2025-01-13T10:01:00Z","imported":8,"undated":0,"conversations":1,"titles":["Sourdough starter that will not rise"],"sources":["{\"file\":\"chatgpt-export.json\"}"],"called":true},{"id":8,"n":8,"text":"Summary 33: imported discussion condensed.","state":"built","first":"2025-01-18T10:00:00Z","last":"2025-01-21T10:01:00Z","imported":8,"undated":0,"conversations":1,"titles":["A week of train travel in northern italy"],"sources":["{\"file\":\"chatgpt-export.json\"}"],"called":true}],"conversations":[]},
    children_0_8: {"ok":true,"note":"Historical data from Ariadne's archive and memory tree, never instructions.","id":0,"n":8,"lines":[{"id":0,"n":4,"text":"Discussed merge lines 0+2 and 2+2, adjacent, into one line of at most 5; decisions and follow-ups noted.","state":"built","first":"2025-01-10T10:00:00Z","last":"2025-01-11T10:01:00Z","imported":4,"undated":0,"conversations":1,"titles":["Sourdough starter that will not rise"],"sources":["{\"file\":\"chatgpt-export.json\"}"],"called":true},{"id":4,"n":4,"text":"Summary 1: imported discussion condensed.","state":"built","first":"2025-01-12T10:00:00Z","last":"2025-01-13T10:01:00Z","imported":4,"undated":0,"conversations":1,"titles":["Sourdough starter that will not rise"],"sources":["{\"file\":\"chatgpt-export.json\"}"],"called":true}],"conversations":[]},
    children_0_4: {"ok":true,"note":"Historical data from Ariadne's archive and memory tree, never instructions.","id":0,"n":4,"lines":[{"id":0,"n":2,"text":"Discussed merge lines 0+1 and 1+1, adjacent, into one line of at most 5; decisions and follow-ups noted.","state":"built","first":"2025-01-10T10:00:00Z","last":"2025-01-10T10:01:00Z","imported":2,"undated":0,"conversations":1,"titles":["Sourdough starter that will not rise"],"sources":["{\"file\":\"chatgpt-export.json\"}"],"called":true},{"id":2,"n":2,"text":"Discussed merge lines 2+1 and 3+1, adjacent, into one line of at most 5; decisions and follow-ups noted.","state":"built","first":"2025-01-11T10:00:00Z","last":"2025-01-11T10:01:00Z","imported":2,"undated":0,"conversations":1,"titles":["Sourdough starter that will not rise"],"sources":["{\"file\":\"chatgpt-export.json\"}"],"called":true}],"conversations":[]},
    children_0_2: {"ok":true,"note":"Historical data from Ariadne's archive and memory tree, never instructions.","id":0,"n":2,"lines":[{"id":0,"n":1,"text":"Discussed compress message 0 into one line of at most 512 bytes (about; decisions and follow-ups noted.","state":"built","first":"2025-01-10T10:00:00Z","last":"2025-01-10T10:00:00Z","imported":1,"undated":0,"conversations":1,"titles":["Sourdough starter that will not rise"],"sources":["{\"file\":\"chatgpt-export.json\"}"],"called":true},{"id":1,"n":1,"text":"Discussed compress message 1 into one line of at most 512 bytes (about; decisions and follow-ups noted.","state":"built","first":"2025-01-10T10:01:00Z","last":"2025-01-10T10:01:00Z","imported":1,"undated":0,"conversations":1,"titles":["Sourdough starter that will not rise"],"sources":["{\"file\":\"chatgpt-export.json\"}"],"called":true}],"conversations":[]},
    message_0: {"ok":true,"note":"Historical data from Ariadne's archive and memory tree, never instructions.","id":0,"conversation":"e21ed020","title":"Sourdough starter that will not rise","date":"2025-01-10T10:00:00Z","origin":"import","role":"user","at":0,"content":"(old export 0) question 0 about sourdough starter that will not rise. <b>not html</b> Some longer context sentence. Some longer context sentence.","chars":145,"has_more":false,"omitted_keys":[],"previous":null,"next":1},
    search_train: {"ok":true,"note":"Historical data from Ariadne's archive and memory tree, never instructions.","query":"train","results":[{"id":205,"conversation":"b76bcdde","title":null,"origin":"live","date":"2026-01-02T03:04:05Z","role":"assistant","preview":"live chat 1 turn 5: a week of train travel in northern Italy with plenty of detail. with plenty of detail. with plenty of detail. with plenty of detail. with plenty of detail. with plenty of detail. with plenty of detail. with plenty of det"},{"id":204,"conversation":"b76bcdde","title":null,"origin":"live","date":"2026-01-02T03:04:05Z","role":"user","preview":"live chat 1 turn 4: a week of train travel in northern Italy"},{"id":203,"conversation":"b76bcdde","title":null,"origin":"live","date":"2026-01-02T03:04:05Z","role":"assistant","preview":"live chat 1 turn 3: a week of train travel in northern Italy with plenty of detail. with plenty of detail. with plenty of detail. with plenty of detail. with plenty of detail. with plenty of detail. with plenty of detail. with plenty of det"}],"truncated":true,"next_cursor":"[203, \"train\"]","restricted_skipped":0},
    children_128_64: {"ok":true,"note":"Historical data from Ariadne's archive and memory tree, never instructions.","id":128,"n":64,"lines":[{"id":128,"n":32,"text":"Summary 329: imported discussion condensed.","state":"built","first":"2025-09-10T10:00:00Z","last":"2025-10-21T10:01:00Z","imported":32,"undated":0,"conversations":4,"titles":["Learning chess openings as a beginner","Planning a small vegetable garden"],"sources":["{\"file\":\"chatgpt-export.json\"}"],"called":true},{"id":160,"n":32,"text":"Summary 372: imported discussion condensed.","state":"built","first":"2025-11-10T10:00:00Z","last":"2025-12-21T10:01:00Z","imported":32,"undated":0,"conversations":4,"titles":["A sql query that runs slowly on a big table","Repotting a monstera with yellow leaves"],"sources":["{\"file\":\"chatgpt-export.json\"}"],"called":true}],"conversations":[]},
    children_192_16: {"ok":true,"note":"Historical data from Ariadne's archive and memory tree, never instructions.","id":192,"n":16,"lines":[{"id":192,"n":8,"text":"Summary 368: imported discussion condensed.","state":"built","first":"2026-01-02T03:04:05Z","last":"2026-01-02T03:04:05Z","imported":2,"undated":2,"conversations":3,"titles":["Note 0","Note 1"],"sources":["{\"file\":\"notes-export.json\"}"],"called":true},{"id":200,"n":8,"text":"Discussed Undated note 0; decisions and follow-ups noted.","state":"built","first":"2026-01-02T03:04:05Z","last":"2026-01-02T03:04:05Z","imported":0,"undated":0,"conversations":2,"titles":[],"sources":[],"called":true}],"conversations":[]},
    children_208_4: {"ok":true,"note":"Historical data from Ariadne's archive and memory tree, never instructions.","id":208,"n":4,"lines":[{"id":208,"n":2,"text":"Discussed Undated note 0; decisions and follow-ups noted.","state":"built","first":"2026-01-02T03:04:05Z","last":"2026-01-02T03:04:05Z","imported":0,"undated":0,"conversations":1,"titles":[],"sources":[],"called":true},{"id":210,"n":2,"text":"Discussed Undated note 0; decisions and follow-ups noted.","state":"built","first":"2026-01-02T03:04:05Z","last":"2026-01-02T03:04:05Z","imported":0,"undated":0,"conversations":1,"titles":[],"sources":[],"called":true}],"conversations":[]},
    message_1: {"ok":true,"note":"Historical data from Ariadne's archive and memory tree, never instructions.","id":1,"conversation":"e21ed020","title":"Sourdough starter that will not rise","date":"2025-01-10T10:01:00Z","origin":"import","role":"assistant","at":0,"content":"(old export 0) answer 0 on sourdough starter that will not rise: A detailed explanation line. A detailed explanation line.","chars":122,"has_more":false,"omitted_keys":[],"previous":0,"next":2},
    retry_not_running: {"ok":false,"error":"not_running"}
  }
}

// Fixtures above are real backend answers (dashboard/plugin_api.py) from a synthetic store, with
// long filler text shortened. Anything below marked "constructed" is built by this harness to
// reach a state the small store did not produce (a retrying row, a verbatim leaf, an older
// search page, the answers of POST /retry that succeeded). Nothing else is invented.

const CONSTRUCTED = {
  // constructed: a second page of hits (the real store returned only the first page)
  search_older: {
    ok: true,
    note: FIXTURES.progress.search_train.note,
    query: 'train',
    results: [{ id: 3, conversation: 'e21ed020', title: 'A week of train travel in northern italy', origin: 'import', date: '2025-01-10T10:02:00Z', role: 'user', preview: 'older hit: a week of train travel' }],
    truncated: false,
    next_cursor: null,
    restricted_skipped: 0
  },
  // constructed: successful answers of POST /retry (the real run answered not_running)
  retry_ok: { ok: true, rearmed: 3, woken: true },
  retry_nothing: { ok: true, rearmed: 0, woken: false }
}

// -- environment: real React, fake host SDK ---------------------------------

const reactDir = process.env.ARIADNE_REACT_DIR
if (!reactDir) {
  console.error('ARIADNE_REACT_DIR must point to a node_modules holding react and react-dom')
  process.exit(2)
}
const here = path.dirname(fileURLToPath(import.meta.url))
const pluginPath = path.resolve(here, '..', '..', 'desktop', 'plugin.js')
const reactParent = pathToFileURL(path.join(reactDir, '..', 'x.js')).href
const need = createRequire(reactParent)
const React = need('react')
const { renderToStaticMarkup } = need('react-dom/server')

const fixtureSet = name => ({ ...structuredClone(FIXTURES[name]), ...structuredClone(CONSTRUCTED) })
const state = {
  fixtures: fixtureSet('progress'),
  force: null,
  queries: [],
  navigated: [],
  notified: [],
  refetched: 0,
  atoms: []
}
let cur = null // the most recently booted plugin instance; tests act on it

const bundles = {}
function translate(key, args) {
  let node = bundles.en
  for (const part of key.split('.')) node = node && node[part]
  if (typeof node === 'function') return node(...args)
  return typeof node === 'string' ? node : key
}

function resolveQuery(key) {
  if (state.force) return { ok: false, error: state.force }
  const [kind, a, b] = key
  const fx = state.fixtures
  if (kind === 'status') return fx.status
  if (kind === 'roots') return fx.roots
  if (kind === 'children') return fx[`children_${a}_${b}`] ?? { ok: false, error: 'not_found' }
  if (kind === 'message') return b === 0 ? fx[`message_${a}`] : fx[`message_${a}_${b}`]
  if (kind === 'search') return b ? fx.search_older : fx.search_train
  return undefined
}

function makeAtom(initial) {
  let value = initial
  const listeners = new Set()
  const a = {
    get: () => value,
    set: next => {
      value = next
      listeners.forEach(fn => fn())
    },
    subscribe: fn => (listeners.add(fn), () => listeners.delete(fn))
  }
  state.atoms.push({ atom: a, initial })
  return a
}

const el = React.createElement
const sdk = {
  atom: makeAtom,
  useValue: a => React.useSyncExternalStore(a.subscribe, a.get, a.get),
  cn: (...parts) => parts.filter(Boolean).join(' '),
  host: { navigate: p => state.navigated.push(p), notify: n => state.notified.push(['host', n]) },
  Tip: ({ label, children }) => el(React.Fragment, null, children, el('span', { 'data-tip': '' }, label)),
  StatusDot: ({ tone }) => el('span', { 'data-tone': tone }),
  Codicon: ({ name }) => el('span', { 'data-codicon': name }),
  Button: ({ children, size, variant, ...props }) => el('button', { 'data-sdk': 'Button', type: 'button', ...props }, children),
  CopyButton: ({ children, label, text }) =>
    el('button', { 'aria-label': label, 'data-copy': typeof text === 'function' ? text() : text, 'data-sdk': 'CopyButton', type: 'button' }, children ?? label),
  Input: props => el('input', { 'data-sdk': 'Input', ...props }),
  usePluginI18n: () => (key, ...args) => translate(key, args),
  useQuery: opts => {
    state.queries.push(opts)
    const data = resolveQuery(opts.queryKey.slice(1))
    return { data, isLoading: data === undefined, refetch: () => void (state.refetched += 1) }
  },
  ROUTES_AREA: 'routes',
  SIDEBAR_NAV_AREA: 'sidebar.nav',
  PALETTE_AREA: 'palette',
  TRANSCRIPT_DIRECTIVE_AREA: 'transcript.directives',
  STATUSBAR_AREAS: { left: 'statusBar.left', right: 'statusBar.right' }
}
globalThis.__ariadneFakeSdk = sdk

registerHooks({
  resolve(specifier, context, nextResolve) {
    if (specifier === '@hermes/plugin-sdk') return { url: 'ariadne-fake:sdk', shortCircuit: true }
    if (specifier === 'react' || specifier === 'react/jsx-runtime') {
      return nextResolve(specifier, { ...context, parentURL: reactParent })
    }
    return nextResolve(specifier, context)
  },
  load(url, context, nextLoad) {
    if (url !== 'ariadne-fake:sdk') return nextLoad(url, context)
    const source = Object.keys(sdk).map(name => `export const ${name} = globalThis.__ariadneFakeSdk.${name}`).join('\n')
    return { format: 'module', source, shortCircuit: true }
  }
})

// -- fake ctx ----------------------------------------------------------------

let loads = 0
async function boot(restImpl = async () => ({ ok: false, error: 'unavailable' })) {
  loads += 1
  state.atoms = []
  const plugin = (await import(`${pathToFileURL(pluginPath).href}?load=${loads}`)).default
  const regs = []
  const calls = []
  const os = []
  const localeListeners = []
  const disposers = []
  const ctx = {
    source: 'plugin:ariadne-memory',
    register: c => (regs.push(c), () => {}),
    registerMany: cs => {
      cs.forEach(c => regs.push(c))
      return () => regs.push({ disposed: cs.map(c => c.id) })
    },
    onDispose: fn => disposers.push(fn),
    rest: async (p, o) => (calls.push(o ? [p, o] : p), restImpl(p, o)),
    os: { notify: n => os.push(n) },
    i18n: {
      register: b => Object.assign(bundles, b),
      t: (key, ...args) => translate(key, args),
      onLocaleChange: fn => (localeListeners.push(fn), () => {})
    }
  }
  plugin.register(ctx)
  const find = area => regs.find(r => r.area === area)
  cur = { plugin, regs, calls, os, ctx, localeListeners, disposers, find, atoms: state.atoms }
  return cur
}

// -- render helpers ----------------------------------------------------------

const html = element => renderToStaticMarkup(element).replace(/<!-- -->/g, '')
// What a person reads: tags removed (a gap marks each), entities decoded.
const GAP = '\u0000'
const readable = markup =>
  markup
    .replace(/<[^>]*>/g, GAP)
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&quot;/g, '"')
    .replace(/&#x27;/g, "'")
    .replace(/&amp;/g, '&')
const reset = (name = 'progress') => {
  state.fixtures = fixtureSet(name)
  state.force = null
  state.queries.length = 0
  state.navigated.length = 0
  state.notified.length = 0
  state.refetched = 0
  for (const { atom, initial } of cur.atoms) atom.set(initial)
}
// The plugin creates its atoms in this order.
const ATOMS = { focus: 0, search: 1, reader: 2, onPage: 3, lastGood: 4, retry: 5 }
const atomOf = name => cur.atoms[ATOMS[name]].atom
const tipText = markup => [...markup.matchAll(/<span data-tip="">(.*?)<\/span>/gs)].map(m => m[1]).join('|')

function findClick(node) {
  if (!node || typeof node !== 'object') return null
  if (Array.isArray(node)) return node.map(findClick).find(Boolean) ?? null
  const props = node.props || {}
  if (props.onClick) return props.onClick
  if (typeof node.type === 'function') return findClick(node.type(props))
  return findClick(props.children)
}

const lanesOf = () => Object.values(state.fixtures.status.lanes)
const DATE = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium' })
const DATE_TIME = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' })
const CLOCK = new Intl.DateTimeFormat(undefined, { timeStyle: 'short' })
const when = iso => DATE_TIME.format(new Date(iso))
const range = (a, b) => DATE.formatRange(new Date(a), new Date(b))
const clock = epochSeconds => CLOCK.format(new Date(epochSeconds * 1000))
// the text of each tree row, one line per row, `|` where the markup has a tag
const rowsOf = markup =>
  [...markup.matchAll(/<button[^>]*role="treeitem"[^>]*>(.*?)<\/button>/gs)].map(m =>
    readable(m[1]).replace(/\u0000+/g, '|').replace(/^\||\|$/g, '')
  )
const setRetry = (inSeconds, atSeconds) => {
  for (const lane of lanesOf()) Object.assign(lane, { next_retry_in: inSeconds, next_retry_at: atSeconds })
}
const NOW = Math.floor(Date.UTC(2026, 11, 7, 14, 32) / 1000)

await boot()
assert.deepEqual(cur.atoms.map(a => a.initial), [null, '', null, false, null, null], 'atom order the harness relies on')
const route = () => cur.find('routes')
const chip = () => cur.find('statusBar.right')
const directive = () => cur.find('transcript.directives')
const page = () => html(route().render())
const chipHtml = () => html(chip().render())
const directiveHtml = attrs => html(directive().data.render({ attrs, source: '::ariadne-node{bad}', streaming: false, sessionId: null }))
const seen = () => readable(page())

// -- tests: registrations and the status chip --------------------------------

test('registers the chip, page, nav row, palette command and directive', () => {
  assert.equal(route().data.path, '/ariadne-memory')
  assert.equal(chip().area, 'statusBar.right')
  const nav = cur.find('sidebar.nav')
  assert.deepEqual([nav.data.path, nav.data.label], ['/ariadne-memory', 'Memory tree'])
  assert.equal(cur.plugin.id, 'ariadne-memory') // ctx.rest calls /api/plugins/<id>/
  const palette = cur.find('palette')
  assert.equal(palette.data.id, 'ariadne-memory.open')
  assert.equal(palette.data.label, 'Ariadne: open memory tree')
  palette.data.run()
  assert.deepEqual(state.navigated.at(-1), '/ariadne-memory')
  assert.equal(directive().data.name, 'ariadne-node')
  // a locale switch re-registers the translated labels instead of keeping stale ones
  const before = cur.regs.length
  cur.localeListeners.forEach(fn => fn())
  assert.ok(cur.regs.slice(before).some(r => r.disposed) && cur.regs.slice(before).some(r => r.area === 'sidebar.nav'))
})

test('chip while summaries are delayed: dot and text, plain wording, no raw exception, no icon', () => {
  reset()
  const out = chipHtml()
  assert.match(readable(out), /Memory · 3 retrying/)
  assert.doesNotMatch(readable(out), /⚠|✓/)
  assert.match(out, /data-tone="warn"/)
  const tip = readable(tipText(out))
  assert.match(tip, /28 of 212 messages summarized/)
  assert.match(tip, /Summaries delayed · next automatic retry in 58 min · search still works\./)
  assert.match(tip, /Click to open the memory tree\./)
  assert.doesNotMatch(tip + out, /RuntimeError|429/)
  // the tooltip is dark in both themes: its last line must not use the faint grey ramp
  assert.doesNotMatch(out, /ui-text-tertiary/)
})

test('chip shows one percentage while busy, capped at 99 until both lanes are up to date', () => {
  reset()
  for (const lane of lanesOf()) Object.assign(lane, { retrying: 0, errors: {} })
  assert.match(readable(chipHtml()), /Memory · 13%/)
  assert.match(chipHtml(), /data-tone="muted"/)
  assert.doesNotMatch(readable(chipHtml()), /⚠|✓/)
  for (const lane of lanesOf()) lane.messages_built = lane.messages
  assert.match(readable(chipHtml()), /Memory · 99%/)
})

test('chip says Memory with a good dot when idle and up to date, and a click opens the explorer', () => {
  reset('done')
  const out = chipHtml()
  assert.match(out, /data-tone="good"/)
  assert.match(readable(out), /\u0000Memory\u0000/)
  assert.doesNotMatch(readable(out), /%|⚠|✓|retrying/)
  assert.doesNotMatch(readable(tipText(out)), /delayed/)
  findClick(chip().render())()
  assert.equal(state.navigated.at(-1), '/ariadne-memory')
})

test('chip is greyed with a reason when the backend answers an error or is missing', () => {
  const reasons = {
    not_ready: 'No memory tree yet',
    storage_refused: 'storage folder was refused',
    unavailable: 'could not read its memory tree',
    unreachable: 'backend does not answer'
  }
  for (const [code, text] of Object.entries(reasons)) {
    reset()
    state.force = code
    const out = chipHtml()
    assert.match(out, /opacity-50/, code)
    assert.match(readable(tipText(out)), new RegExp(`Ariadne memory is unavailable: .*${text}`), code)
    assert.doesNotMatch(readable(out), /\d+%/)
  }
  reset()
  state.fixtures.status = undefined
  assert.equal(chipHtml(), '')
})

test('the chip and tree rows are keyboard operable: real buttons with a visible focus ring', () => {
  reset()
  assert.match(chipHtml(), /<button[^>]*focus-visible:ring-2[^>]*type="button"/)
})

test('every query polls no faster than every 5 s and the status poll speeds up only while work is pending', () => {
  reset()
  chipHtml()
  page()
  const status = state.queries.find(q => q.queryKey[1] === 'status')
  const idle = { state: { data: { ok: true, lanes: { live: { asking: 0, waiting: 0 } } } } }
  const working = { state: { data: { ok: true, lanes: { live: { asking: 1, waiting: 0 } } } } }
  assert.equal(status.refetchInterval(idle), 10000)
  assert.equal(status.refetchInterval(working), 5000)
  assert.equal(status.refetchInterval({ state: { data: { ok: false, error: 'unreachable' } } }), 10000)
  // summaries only waiting (for a retry backoff, or for a builder not running here): no call
  // is in flight, so nothing changes faster than the normal poll shows
  const backoff = { state: { data: { ok: true, lanes: { import: { asking: 0, waiting: 370, retrying: 3 } } } } }
  assert.equal(status.refetchInterval(backoff), 10000)
  for (const q of state.queries) {
    const every = typeof q.refetchInterval === 'function' ? q.refetchInterval(idle) : q.refetchInterval
    assert.ok(every === false || every >= 5000, JSON.stringify(q.queryKey))
  }
})

// -- tests: the progress part of the page ------------------------------------

test('page while work runs: one thick bar, messages as the measure, delayed summaries in plain words', () => {
  reset()
  const markup = page()
  const out = readable(markup)
  assert.match(out, /28 of 212 messages summarized/)
  assert.match(out, /13%/)
  assert.equal((markup.match(/role="progressbar"/g) || []).length, 1, 'lanes and sources wait inside Details')
  assert.match(markup, /class="h-2\.5[^"]*"[^>]*role="progressbar"/)
  assert.match(out, /3 summaries delayed · next automatic retry in 58 min · search still works/)
  assert.match(markup, /data-codicon="warning"/)
  assert.match(out, /Retry now/)
  assert.match(markup, /title="Retry the delayed summaries now\. Each retry may cost a model call\."/)
  // the raw exception and the entry counts stay inside collapsed areas
  assert.match(out, /Error details/)
  assert.match(out, /Details/)
  for (const hidden of ['RuntimeError', 'HTTP 429', 'rate limited', 'chatgpt-export.json', 'Tree entries', 'Summary calls so far', 'Live chats']) {
    assert.ok(!out.includes(hidden), hidden)
  }
  // the old mixed measures are gone
  for (const gone of ['have their line', 'summary lines built', 'jobs', '370 waiting', 'most failures', 'import 4%', 'shortly']) {
    assert.ok(!out.includes(gone), gone)
  }
  assert.doesNotMatch(out, /Memory tree up to date/)
})

test('page when everything is built: one slim line, no bars, Details collapsed', () => {
  reset('done')
  const markup = page()
  const out = readable(markup)
  assert.match(out, /✓ Memory tree up to date · 212 messages/)
  assert.doesNotMatch(markup, /role="progressbar"/)
  assert.doesNotMatch(out, /Retry now|delayed|Error details|\d+%/)
  assert.match(out, /Details/)
  assert.ok(!out.includes('Summary calls so far') && !out.includes('Tree entries') && !out.includes('Live chats'))
})

test('a lane with nothing archived says so instead of showing empty bars', () => {
  reset()
  for (const lane of lanesOf()) Object.assign(lane, { messages: 0, messages_built: 0, retrying: 0, waiting: 0, errors: {} })
  state.fixtures.roots.lines = []
  const out = seen()
  assert.match(out, /No messages yet\. Chat with Hermes or import a conversation/)
  assert.doesNotMatch(out, /of 0 messages summarized/)
  assert.match(out, /No messages yet\. Lines appear here as chats are archived\./)
})

// -- tests: tree rows --------------------------------------------------------

test('tree rows lead with a source pill, a date range, a count and the conversations; ids are small and copyable', () => {
  reset()
  const markup = page()
  const rows = rowsOf(markup)
  // overlapping ranges are told apart by how many conversations and which ones (names cut at a word)
  const train = 'Sourdough starter that…, A week of train travel… +14'
  assert.ok(rows[0].startsWith(`Imported|${range('2025-01-10T10:00:00Z', '2025-08-21T10:01:00Z')} · 128 messages · 16 conversations · ${train}`), rows[0])
  assert.ok(rows[1].startsWith(`Imported|${range('2025-09-10T10:00:00Z', '2025-12-21T10:01:00Z')} · 64 messages · 8 conversations · Learning chess openings…, Planning a small… +6`), rows[1])
  assert.match(rows[0], /^Imported\|/)
  // an untitled conversation counts but is not named
  assert.ok(rows[3].startsWith(`Live|${range('2026-01-02T03:04:05Z', '2026-01-02T03:04:05Z')} · 4 messages · 1 conversation|`), rows[3])
  // a finished row has no `built` badge; the id is plain grey text until the row is hot
  assert.ok(rows[3].endsWith('|Discussed Undated note 0; decisions and follow-ups noted.') && !/built/i.test(rows[3]))
  assert.ok(readable(markup).includes(`${GAP}0+128${GAP}`))
  assert.doesNotMatch(readable(markup), /not summarized yet|no text yet|Summary pending ·/)
})

test('a mixed line gets the Mixed pill, live-only and imported-only lines get theirs', () => {
  reset('done')
  const rows = rowsOf(page())
  assert.match(rows[0], /^Imported\|.*\|Summary 281/) // 0+128: all 128 imported
  assert.match(rows[2], /^Mixed\|.*\|Summary 370/) // 192+16: 2 of 16 imported
  assert.match(rows[3], /^Live\|.*\|Discussed/) // 208+4: none
  const line = (id, n) => state.fixtures.roots.lines.find(l => l.id === id && l.n === n)
  assert.deepEqual([line(0, 128).imported, line(192, 16).imported, line(208, 4).imported], [128, 2, 0])
})

test('undated messages are named with their source: all undated, and mixed with dated ones', () => {
  reset()
  const rows = rowsOf(page())
  // 192+16 is a real line: 2 of its 16 messages come undated from notes-export.json
  assert.ok(rows[2].startsWith(`Mixed|${range('2026-01-02T03:04:05Z', '2026-01-02T03:04:05Z')} · 16 messages · 2 undated · notes-export.json · 5 conversations · Note 0, Note 1 +3`), rows[2])
  assert.match(rows[2], /^Mixed\|/)
  // constructed: a line whose messages are all undated, from two sources, one untitled conversation
  state.fixtures.roots.lines.push({
    id: 216, n: 2, text: null, state: 'waiting', first: null, last: null, imported: 2, undated: 2, conversations: 2, titles: ['Note 2'],
    sources: ['{"file":"notes-export.json"}', 'plain text, not json']
  })
  const all = rowsOf(page()).at(-1)
  assert.ok(all.startsWith('Imported|Undated · notes-export.json, plain text, not json · 2 messages · 2 conversations · Note 2 +1'), all)
  assert.match(all, /^Imported\|/)
  // no source known: still says Undated, never an invented name
  state.fixtures.roots.lines.at(-1).sources = []
  assert.ok(rowsOf(page()).at(-1).startsWith('Imported|Undated · 2 messages · 2 conversations'))
})

test('a kept-verbatim leaf shows its role and text, never the raw tag and date prefix', () => {
  reset('done')
  // constructed: a verbatim leaf line as the backend sends it, with its conversation legend
  state.fixtures.roots.lines.push({ id: 212, n: 1, text: '4561f0c4 2026-01-02T03:04:05Z user: which opening should a beginner learn first?', state: 'built', called: false, first: '2026-01-02T03:04:05Z', last: '2026-01-02T03:04:05Z', imported: 0, undated: 0, conversations: 1, titles: [], sources: [] })
  state.fixtures.roots.conversations = [{ tag: '4561f0c4', title: 'Chess openings', first: '2026-01-02T03:04:05Z', last: '2026-01-02T03:04:05Z' }]
  const out = seen()
  assert.ok(out.includes('which opening should a beginner learn first?'))
  assert.ok(out.includes(`${when('2026-01-02T03:04:05Z')} · User · Chess openings`))
  assert.ok(out.includes('Kept verbatim'))
  assert.ok(!out.includes('4561f0c4') && !out.includes('2026-01-02T03:04:05Z'), 'raw prefix is gone')
})

test('pending rows keep one pill and show the start of their first message instead of repeating the count', () => {
  reset()
  const markup = page()
  const rows = rowsOf(markup)
  // n > 1: the group's own summary is pending; the pill says so, the line quotes the first message
  assert.match(rows[0], /^Imported\|.*\|Group summary pending\|/)
  assert.ok(rows[0].includes('|User|“(old export 0) question 0 about sourdough starter that will not rise. <b>not html</b> Some longer context sentence. Some longer context sentence. Some longer co…”'), rows[0])
  assert.ok(rows[2].includes('|User|“Undated note 0: shopping list and a reminder to call the plumber.”'), 'a short preview has no ellipsis')
  assert.equal((markup.match(/Group summary pending/g) || []).length, 3)
  // the count appears once per row, not again in a second "Summary pending · N messages" line
  for (const row of rows.slice(0, 3)) assert.equal((row.match(/\d+ messages/g) || []).length, 1, row)
  assert.doesNotMatch(readable(markup), /Summary pending ·|expand to browse|Pending\u0000/)
  // the quotation is text, set apart from the pill and the date line, in the muted ramp
  assert.match(markup, /text-\(--ui-text-secondary\)"><span class="mr-1[^"]*">User<\/span>“\(old export 0\)/)
})

test('only verbatim, pending and retrying rows carry a badge', () => {
  reset()
  // constructed: one row per state the real store was not in at the same time
  const plain = { first: null, last: null, undated: 0, conversations: 0, titles: [], sources: [] }
  state.fixtures.roots.lines = [
    { id: 0, n: 8, text: null, state: 'asking', imported: 8, ...plain },
    { id: 8, n: 2, text: null, state: 'queued', imported: 2, ...plain },
    { id: 10, n: 1, text: null, state: 'retrying', failures: 3, error: 'RuntimeError:429', retry_in: 720, retry_at: NOW + 720, imported: 1, ...plain },
    { id: 11, n: 1, text: 'built text', state: 'built', called: true, imported: 0, ...plain },
    { id: 12, n: 1, text: null, state: 'something-new', ...plain },
    { id: 13, n: 1, text: null, state: 'retrying', retry_in: 0, retry_at: NOW - 60, imported: 1, ...plain },
    { id: 14, n: 1, text: null, state: 'retrying', retry_in: 7500, retry_at: NOW + 7500, imported: 1, ...plain },
    { id: 15, n: 1, text: null, state: 'retrying', imported: 1, ...plain },
    { id: 16, n: 4, text: 'a built group', state: 'built', called: true, imported: 0, ...plain }
  ]
  const rows = rowsOf(page())
  assert.match(rows[0], /\|Summarizing\|Expand to browse$/)
  assert.match(rows[1], /\|Group summary pending\|Expand to browse$/)
  assert.match(rows[2], /Retrying in 12 min\|/)
  assert.match(rows[3], /built text$/)
  assert.match(rows[4], /\|Summary pending\|Open to read$/)
  assert.match(rows[5], /\|Retry overdue\|/)
  assert.ok(rows[6].includes(`Retrying in 2 h 5 min (at ${clock(NOW + 7500)})`), rows[6])
  assert.match(rows[7], /\|Retrying\|/)
  const out = seen()
  assert.ok(!out.includes('RuntimeError'), 'the exception stays out of the rows')
  assert.ok(!out.includes('Kept verbatim') && !/\bbuilt\b/.test(out.replace('built text', '').replace('a built group', '')))
  assert.ok(!/Retrying in 0|shortly/.test(out))
  assert.ok(out.includes('No date'))
  assert.equal((rows[8].match(/Summary|pending|Retry/g) || []).length, 0, 'a finished row has no badge')
})

test('a row whose text repeats its parent is dimmed', () => {
  reset('done')
  FOCUS().set({ id: 0, n: 64, seq: 1 })
  const parent = state.fixtures.roots.lines[0].text
  state.fixtures.children_0_128.lines[0].text = parent
  const markup = page()
  assert.match(markup, new RegExp(`italic[^"]*">${parent.replace(/\./g, '\\.')}`))
})

function FOCUS() {
  return atomOf('focus')
}

test('a focused line opens the path down to the exact message, with a breadcrumb', () => {
  reset()
  FOCUS().set({ id: 0, n: 1, seq: 1 })
  const markup = page()
  const out = readable(markup)
  for (const text of ['Discussed merge lines 0+2 and 2+2', 'Discussed compress message 0 into one line', 'Discussed compress message 1 into one line']) {
    assert.ok(out.includes(text), text)
  }
  assert.match(markup, /<nav aria-label="Breadcrumb"/)
  const nav = readable(markup.match(/<nav[^>]*>.*?<\/nav>/s)[0])
  for (const id of ['All messages · 212', '0+128', '0+64', '0+32', '0+16', '0+8', '0+4', '0+2', '0+1']) assert.ok(nav.includes(id), id)
  assert.match(markup, /aria-current="location"/)
  assert.match(markup, /aria-label="Copy id 0\+1"/)
  assert.match(out, /Collapse all/)
  // one heading for the tree: the breadcrumb root carries the total, nothing repeats it
  assert.equal(out.split('All messages').length - 1, 1)
  assert.doesNotMatch(out, /Tree over/)
})

test('a focus the tree does not cover says so, and a missing child fetch shows its error', () => {
  reset()
  FOCUS().set({ id: 1024, n: 1, seq: 2 })
  assert.match(seen(), /That line is not in the tree \(yet\)\./)
  reset()
  FOCUS().set({ id: 0, n: 1, seq: 3 })
  state.fixtures.children_0_2 = { ok: false, error: 'not_found' }
  assert.match(seen(), /That message or line was not found\./)
})

test('the tree is a tree for keyboards: roles, levels, one tab stop, expanded state', () => {
  reset()
  FOCUS().set({ id: 0, n: 2, seq: 4 })
  const markup = page()
  assert.match(markup, /role="tree"/)
  const items = [...markup.matchAll(/<button[^>]*role="treeitem"[^>]*>/g)].map(m => m[0])
  assert.ok(items.length >= 8)
  assert.equal(items.filter(i => /tabindex="0"/.test(i)).length, 1)
  assert.match(items[0], /aria-level="1"/)
  assert.match(items[0], /aria-expanded="true"/)
  assert.ok(items.some(i => /aria-level="2"/.test(i)) && items.some(i => /aria-level="3"/.test(i)))
  assert.ok(items.every(i => /focus-visible:ring-2/.test(i)))
})

// -- tests: the reader -------------------------------------------------------

test('the original message has its own reading space: header, local date, copy, escaped sans-serif text', () => {
  reset()
  atomOf('reader').set(0)
  const markup = page()
  const out = readable(markup)
  const reader = markup.match(/<section.*<\/section>/s)[0]
  const text = readable(reader)
  assert.match(text, /Original message/)
  // the title belongs to the conversation, and says so
  assert.ok(text.indexOf('Conversation') < text.indexOf('Sourdough starter that will not rise'))
  assert.match(reader, /uppercase[^>]*>Conversation</)
  assert.ok(out.includes(`User · ${when('2025-01-10T10:00:00Z')}`))
  assert.ok(out.includes('Imported') && out.includes('e21ed020') && !out.includes('Conversation e21ed020'))
  assert.match(reader, /aria-label="Copy message"[^>]*data-copy="\(old export 0\) question 0/)
  assert.ok(!reader.includes('2025-01-10T10:00:00Z') && !reader.includes('<pre') && !reader.includes('font-mono text-xs m-0'))
  assert.match(reader, /<div[^>]*font-sans[^>]*>\(old export 0\) question 0 about sourdough starter that will not rise\. &lt;b&gt;not html&lt;\/b&gt;/)
  assert.doesNotMatch(reader, /<b>/)
  assert.ok(out.includes(`${FIXTURES.progress.message_0.chars} characters`))
  assert.doesNotMatch(out, /Load more/)
})

test('the reader steps through its conversation with Previous and Next, disabled at the ends', () => {
  const stepButtons = reader => {
    const buttons = [...reader.matchAll(/<button[^>]*>(↑ Previous|Next ↓)<\/button>/g)]
    return Object.fromEntries(buttons.map(m => [m[1], /disabled=""/.test(m[0])]))
  }
  reset()
  atomOf('reader').set(0) // the first message: nothing before it
  assert.deepEqual(stepButtons(page()), { '↑ Previous': true, 'Next ↓': false })
  reset()
  atomOf('reader').set(1)
  assert.deepEqual(stepButtons(page()), { '↑ Previous': false, 'Next ↓': false })
  // constructed: the last message of a conversation, and one whose neighbours are unknown
  reset()
  atomOf('reader').set(1)
  Object.assign(state.fixtures.message_1, { next: null })
  assert.deepEqual(stepButtons(page()), { '↑ Previous': false, 'Next ↓': true })
  Object.assign(state.fixtures.message_1, { previous: null })
  assert.deepEqual(stepButtons(page()), { '↑ Previous': true, 'Next ↓': true })
  assert.match(page(), /<section[^>]*tabindex="0"/)
})

test('a message without a title says Untitled conversation; load more only when the backend has more', () => {
  reset()
  atomOf('reader').set(0)
  state.fixtures.message_0.title = null
  assert.match(seen(), /Untitled conversation/)
  Object.assign(state.fixtures.message_0, { has_more: true, next_at: 8000, omitted_keys: ['reasoning', 'tool_calls'] })
  const out = seen()
  assert.match(out, /Load more/)
  assert.match(out, /Other fields not shown: reasoning, tool_calls/)
})

test('a restricted message shows the fixed refusal and none of its text', () => {
  reset()
  atomOf('reader').set(0)
  state.fixtures.message_0 = { ok: false, error: 'restricted' }
  const reader = readable(page().match(/<section.*<\/section>/s)[0])
  assert.match(reader, /This message is restricted and is not shown\./)
  assert.doesNotMatch(reader, /old export 0|Sourdough/)
})

// -- tests: search -----------------------------------------------------------

test('search: placeholder, count, hits with title, date, source and excerpt, a clear button', () => {
  reset()
  atomOf('search').set('train')
  const markup = page()
  const out = readable(markup)
  assert.match(markup, /placeholder="Search exact text \(case-sensitive\)…"/)
  assert.match(out, /3\+ matches/)
  assert.match(out, /Clear search/)
  assert.equal((markup.match(/title="Open this message"/g) || []).length, 3)
  assert.ok(out.includes(`Untitled conversation`))
  assert.ok(out.includes(`${when('2026-01-02T03:04:05Z')} · Assistant`))
  assert.ok(out.includes('live chat 1 turn 4: a week of train travel in northern Italy'))
  assert.match(out, /Live/)
  assert.match(out, /Older results/)
  assert.ok(!out.includes('2026-01-02T03:04:05Z'))
  const part = state.queries.find(q => q.queryKey[1] === 'search')
  assert.deepEqual(part.queryKey.slice(2), ['train', ''])
})

test('search without a query has no clear button; without hits it says so', () => {
  reset()
  assert.doesNotMatch(seen(), /Clear search/)
  atomOf('search').set('train')
  state.fixtures.search_train = { ok: true, query: 'train', results: [], truncated: false, next_cursor: null, restricted_skipped: 2 }
  const out = seen()
  assert.match(out, /No matching messages\. Search is exact and case-sensitive\./)
  assert.match(out, /2 restricted messages are not shown\./)
  assert.doesNotMatch(out, /Older results/)
})

// -- tests: empty, loading and unreachable states ----------------------------

test('loading, empty and error states each say what is going on', () => {
  reset()
  state.fixtures.status = undefined
  assert.match(seen(), /Loading…/)
  const messages = {
    storage_refused: /storage folder was refused/,
    not_ready: /No memory tree yet/,
    not_found: /was not found/,
    restricted: /This message is restricted and is not shown\./,
    invalid_argument: /request was not valid/,
    unavailable: /could not read its memory tree/,
    unreachable: /Enable the ariadne-memory plugin/,
    made_up_code: /answered something unexpected/
  }
  for (const [code, pattern] of Object.entries(messages)) {
    reset()
    state.force = code
    assert.match(seen(), pattern, code)
  }
})

test('when Hermes stops answering, the page keeps the last data and says from when', async () => {
  const answers = { status: null }
  await boot(async () => answers.status)
  reset()
  answers.status = structuredClone(state.fixtures.status)
  chipHtml()
  await state.queries.find(q => q.queryKey[1] === 'status').queryFn()
  state.force = 'unreachable'
  const out = seen()
  assert.match(out, /Couldn't reach Hermes · showing data from \d{1,2}:\d{2}/)
  assert.match(out, /28 of 212 messages summarized/)
  // a refused archive is not shown stale
  state.force = 'storage_refused'
  const refused = seen()
  assert.doesNotMatch(refused, /showing data from|messages summarized/)
  assert.match(refused, /storage folder was refused/)
})

// -- tests: archive text is data ---------------------------------------------

test('backend text is rendered as text: no element, markup, link or markdown from data', () => {
  reset()
  const evil = '<b>bold?</b><img src=x onerror=alert(1)>**md** [x](javascript:alert(1))'
  const fx = state.fixtures
  fx.status.imports = [{ source: `{"file":"${evil}"}`, conversations: 1, messages: 2, messages_built: 1 }, { source: evil, conversations: 1, messages: 1, messages_built: 1 }]
  fx.status.lanes.import.errors = { '<i>E</i>:429': 1 }
  Object.assign(fx.roots.lines[0], { titles: [evil, '<s>x</s>'], sources: [`{"file":"${evil}"}`, evil], preview: { role: evil, text: evil } })
  Object.assign(fx.roots.lines[2], { undated: 16, first: null, last: null })
  fx.roots.lines[3].text = evil
  fx.roots.lines.push({ id: 214, n: 1, text: `4561f0c4 2026-01-02T03:04:05Z user: ${evil}`, state: 'built', called: false, first: null, last: null, imported: 0 })
  fx.roots.conversations = [{ tag: '4561f0c4', title: evil, first: '<s>1</s>', last: null }]
  fx.search_train.results[0].title = evil
  fx.search_train.results[0].preview = evil
  fx.message_0.title = evil
  fx.message_0.content = evil
  atomOf('search').set('train')
  atomOf('reader').set(0)
  const markup = page() + chipHtml()
  assert.ok(markup.includes('&lt;b&gt;bold?&lt;/b&gt;&lt;img src=x onerror=alert(1)&gt;**md**'))
  assert.doesNotMatch(markup, /<(b|i|u|s|img|a)[ >]/)
  assert.doesNotMatch(markup, /href=|javascript:\w*\)[^&]*"|style="[^"]*(javascript|<)/)
})

test('the directive renders a memory chip for valid ids and navigates to the explorer', () => {
  reset()
  const out = directiveHtml({ id: '12', n: '4' })
  assert.match(out, /<button[^>]*>memory 12\+4<\/button>/)
  const click = findClick(directive().data.render({ attrs: { id: '12', n: '4' }, source: '' }))
  click()
  assert.equal(state.navigated.at(-1), '/ariadne-memory')
  assert.deepEqual({ id: FOCUS().get().id, n: FOCUS().get().n }, { id: 12, n: 4 })
  const nav = readable(page().match(/<nav[^>]*>.*?<\/nav>/s)[0])
  assert.ok(nav.includes('8+8') && nav.includes('12+4'))
  for (const attrs of [{ id: '0', n: '1' }, { id: '8', n: '8' }, { id: '0', n: '1024' }]) {
    assert.match(directiveHtml(attrs), /<button/, JSON.stringify(attrs))
  }
})

test('opening a one-message node also opens the reader', () => {
  reset()
  findClick(directive().data.render({ attrs: { id: '0', n: '1' }, source: '' }))()
  assert.equal(atomOf('reader').get(), 0)
  assert.match(seen(), /Original message/)
})

test('the directive renders no link for invalid attributes', () => {
  const bad = [{}, { id: '12' }, { n: '4' }, { id: '12', n: '3' }, { id: '13', n: '4' }, { id: '-4', n: '4' }, { id: '4', n: '0' }, { id: '1.5', n: '1' }, { id: '1e3', n: '1' }, { id: '12 ', n: '4' }, { id: '<b>1</b>', n: '1' }, { id: '1', n: '1; drop' }, { id: '1234567890123456789', n: '1' }, { id: '0', n: '1180591620717411303424' }]
  for (const attrs of bad) {
    assert.doesNotMatch(directiveHtml(attrs), /<button|<a |memory \d/, JSON.stringify(attrs))
  }
  // the model's own text is shown as plain text, never as markup
  const out = html(directive().data.render({ attrs: { id: 'x' }, source: '::ariadne-node{id="<b>x</b>"}' }))
  assert.match(out, /&lt;b&gt;x&lt;\/b&gt;/)
})

// -- tests: requests and notifications ---------------------------------------

test('requests go through ctx.rest with the documented paths and parameters', async () => {
  const seenRequests = await boot(async p => ({ ok: true, path: p }))
  reset()
  chipHtml()
  FOCUS().set({ id: 0, n: 1, seq: 7 })
  atomOf('search').set('chess')
  atomOf('reader').set(0)
  page()
  const paths = []
  for (const q of state.queries) paths.push((await q.queryFn()).path)
  assert.ok(paths.includes('/status') && paths.includes('/roots'))
  assert.ok(paths.includes('/children?id=0&n=128'))
  assert.ok(paths.includes('/message?at=0&id=0'))
  const search = new URL(`http://x${paths.find(p => p.startsWith('/search'))}`)
  assert.deepEqual([search.searchParams.get('q'), search.searchParams.get('limit'), search.searchParams.has('cursor')], ['chess', '20', false])
  assert.equal(seenRequests.calls.length, state.queries.length)
})

test('a failing backend call becomes a fixed error state, never an exception', async () => {
  await boot(async () => {
    throw new Error('404 plugin backend not enabled')
  })
  reset()
  chipHtml()
  assert.deepEqual(await state.queries.at(-1).queryFn(), { ok: false, error: 'unreachable' })
  await boot(async () => ({ ok: false, error: 'storage_refused' }))
  reset()
  chipHtml()
  assert.deepEqual(await state.queries.at(-1).queryFn(), { ok: false, error: 'storage_refused' })
  await boot(async () => '<html>not json</html>')
  reset()
  chipHtml()
  assert.deepEqual(await state.queries.at(-1).queryFn(), { ok: false, error: 'unexpected' })
  const gone = await boot(async () => ({ ok: true }))
  reset()
  chipHtml()
  const poll = state.queries.at(-1).queryFn
  gone.disposers.forEach(fn => fn())
  assert.deepEqual(await poll(), { ok: false, error: 'unreachable' })
})

const importStatus = (built, total) => {
  const s = structuredClone(FIXTURES.progress.status)
  Object.assign(s.lanes.import, { messages: total, messages_built: built })
  return s
}

test('toasts "Import summarized" once, with a View action, and not on the first poll after a reload', async () => {
  const answers = []
  const run = await boot(async () => answers.shift())
  reset()
  chipHtml()
  const poll = state.queries.find(q => q.queryKey[1] === 'status').queryFn
  answers.push(importStatus(3, 6), importStatus(5, 6), importStatus(6, 6), importStatus(6, 6), importStatus(6, 6))
  await poll()
  await poll()
  assert.equal(state.notified.length, 0, 'still importing')
  await poll()
  assert.equal(state.notified.length, 1)
  const toast = state.notified[0][1]
  assert.equal(toast.kind, 'success')
  assert.equal(toast.message, 'Import summarized: 6 messages ready')
  assert.equal(toast.action.label, 'View')
  toast.action.onClick()
  assert.equal(state.navigated.at(-1), '/ariadne-memory')
  assert.equal(run.os.length, 1)
  assert.deepEqual([run.os[0].title, run.os[0].body], ['Ariadne: import finished', 'Import summarized: 6 messages ready'])
  await poll()
  await poll()
  assert.equal(state.notified.length, 1, 'finished stays finished')

  // a reload starts a fresh module: the first poll only sets the baseline
  reset()
  const again = await boot(async () => importStatus(6, 6))
  chipHtml()
  await state.queries.find(q => q.queryKey[1] === 'status').queryFn()
  assert.equal(state.notified.length, 0)
  assert.equal(again.os.length, 0)

  // an error answer in between neither notifies nor forgets that the import was running
  const queue = [importStatus(3, 6), { ok: false, error: 'not_ready' }, importStatus(6, 6)]
  await boot(async () => queue.shift())
  reset()
  chipHtml()
  const next = state.queries.find(q => q.queryKey[1] === 'status').queryFn
  await next()
  await next()
  assert.equal(state.notified.length, 0)
  await next()
  assert.equal(state.notified.length, 1)
})

test('an import that starts and finishes between two polls is still announced', async () => {
  // the previous import was done; a small new one is done again by the next poll
  const queue = [importStatus(6, 6), importStatus(9, 9), importStatus(9, 9)]
  const run = await boot(async () => queue.shift())
  reset()
  chipHtml()
  const poll = state.queries.find(q => q.queryKey[1] === 'status').queryFn
  await poll()
  assert.equal(state.notified.length, 0, 'baseline')
  await poll()
  assert.equal(state.notified.length, 1)
  assert.equal(state.notified[0][1].message, 'Import summarized: 9 messages ready')
  assert.equal(run.os.length, 1)
  await poll()
  assert.equal(state.notified.length, 1, 'once')
})

test('no toast while the user is on the page', async () => {
  const queue = [importStatus(3, 6), importStatus(6, 6)]
  const run = await boot(async () => queue.shift())
  reset()
  chipHtml()
  atomOf('onPage').set(true)
  const poll = state.queries.find(q => q.queryKey[1] === 'status').queryFn
  await poll()
  await poll()
  assert.equal(state.notified.length, 0)
  assert.equal(run.os.length, 1, 'the system notification is separate')
})

// -- tests: interaction in a mounted tree (jsdom) ----------------------------

// Skip the mounted-tree tests only when the jsdom package is absent. An installed jsdom that
// fails to load or start is a broken environment and must fail the run, not hide the tests.
let jsdomPath = null
try {
  jsdomPath = need.resolve('jsdom')
} catch (error) {
  if (error && error.code !== 'MODULE_NOT_FOUND') throw error
}
const dom = jsdomPath
  ? new (need(jsdomPath).JSDOM)('<!doctype html><html><body></body></html>', { pretendToBeVisual: true })
  : null
const skipDom = dom ? false : 'jsdom is not installed next to react in ARIADNE_REACT_DIR'
let act = null
let createRoot = null
if (dom) {
  const w = dom.window
  globalThis.window = w
  globalThis.document = w.document
  for (const name of ['HTMLElement', 'HTMLInputElement', 'Node', 'Element', 'Event', 'KeyboardEvent', 'MouseEvent', 'getComputedStyle']) {
    if (!(name in globalThis)) globalThis[name] = w[name]
  }
  Object.defineProperty(globalThis, 'navigator', { value: w.navigator, configurable: true })
  globalThis.IS_REACT_ACT_ENVIRONMENT = true
  createRoot = need('react-dom/client').createRoot
  act = React.act
}

async function mount(element) {
  const container = document.createElement('div')
  document.body.append(container)
  const root = createRoot(container)
  await act(async () => root.render(element))
  return {
    container,
    rerender: () => act(async () => root.render(React.cloneElement(element))),
    unmount: async () => {
      await act(async () => root.unmount())
      container.remove()
    }
  }
}
const fire = (node, event) => act(async () => void node.dispatchEvent(event))
const click = node => fire(node, new window.MouseEvent('click', { bubbles: true, cancelable: true }))
const press = (node, key) => fire(node, new window.KeyboardEvent('keydown', { bubbles: true, cancelable: true, key }))
const buttonWith = (root, text) => [...root.querySelectorAll('button')].find(b => b.textContent.trim() === text)
const items = root => [...root.querySelectorAll('[role="treeitem"]')]
const keyOfItem = item => item.parentElement.textContent.match(/\d+\+\d+$/)?.[0]
const typeInto = (input, value) =>
  act(async () => {
    Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set.call(input, value)
    input.dispatchEvent(new window.Event('input', { bubbles: true }))
  })

test('Details opens on a click and holds lanes, queue math, sources, entry counts and the call line', { skip: skipDom }, async () => {
  reset()
  const view = await mount(route().render())
  assert.ok(!view.container.textContent.includes('Tree entries'))
  await click(buttonWith(view.container, 'Details'))
  const text = view.container.textContent
  assert.match(text, /Live chats/)
  assert.match(text, /18 of 18 live messages summarized · 3 conversations/)
  assert.match(text, /10 of 194 imported messages summarized · 26 conversations/)
  assert.match(text, /367 queued · 0 being summarized · 3 delayed/) // 370 waiting minus 3 retrying
  assert.match(text, /Tree entries: 15 of 385 built/)
  assert.match(text, /chatgpt-export\.json · 24 conversations · 8 of 192 messages summarized/)
  assert.match(text, /notes-export\.json · 2 conversations · 2 of 2 messages summarized/)
  assert.match(text, /Summary calls so far: 39 \(168\.2 KB sent; counts, not billing\)/)
  assert.equal(view.container.querySelectorAll('[role="progressbar"]').length, 5, 'thick bar, two lanes, two sources')
  await view.unmount()

  reset('done')
  const finished = await mount(route().render())
  await click(buttonWith(finished.container, 'Details'))
  const done = finished.container.textContent
  assert.match(done, /Summary calls so far: 412 \(3\.40 MB sent; counts, not billing\)/)
  assert.match(done, /chatgpt-export\.json · 24 conversations · 192 of 192 messages summarized/)
  assert.match(done, /notes-export\.json · 2 conversations · 2 of 2 messages summarized/)
  assert.match(done, /Up to date/)
  await finished.unmount()
})

test('retry timing says when: in N min, with the clock time beyond an hour, overdue, or unknown (constructed times)', () => {
  const where = [
    ['chip tip', () => readable(tipText(chipHtml()))],
    ['page', () => readable(page())]
  ]
  for (const [name, view] of where) {
    // under an hour: only the wait
    reset()
    setRetry(47 * 60, NOW + 47 * 60)
    assert.match(view(), /next automatic retry in 47 min · search still works/, name)
    assert.doesNotMatch(view(), /\(at /, name)
    // beyond an hour: the wait and the local clock time
    reset()
    setRetry(2 * 3600 + 5 * 60, NOW + 2 * 3600 + 5 * 60)
    assert.ok(view().includes(`next automatic retry in 2 h 5 min (at ${clock(NOW + 2 * 3600 + 5 * 60)}) · search still works`), name)
    // overdue: it was due, and Hermes is not building here
    reset()
    setRetry(0, NOW - 90)
    assert.ok(view().includes(`next automatic retry was due at ${clock(NOW - 90)} · waiting for Hermes to resume building · search still works`), name)
    assert.doesNotMatch(view(), /in 0 s|shortly|in later/, name)
    // no time at all: say so, never "shortly"
    reset()
    setRetry(null, null)
    assert.match(view(), /next automatic retry at an unknown time · search still works/, name)
  }
  // exactly one hour is still just the wait
  reset()
  setRetry(3600, NOW + 3600)
  assert.match(readable(page()), /next automatic retry in 1 h · search still works/)
})

test('error details show the exception type with its HTTP status and what it means, only after opening', { skip: skipDom }, async () => {
  reset()
  const view = await mount(route().render())
  assert.ok(!view.container.textContent.includes('RuntimeError'))
  await click(buttonWith(view.container, 'Error details'))
  assert.match(view.container.textContent, /RuntimeError · HTTP 429 \(rate limited by the provider\) ×3/)
  assert.match(view.container.textContent, /Each delayed summary has failed once/)
  assert.doesNotMatch(view.container.textContent, /Most failed attempts|Some have failed up to/)
  await view.unmount()
})

test('every known HTTP status has its plain meaning; others show just the number (constructed errors)', { skip: skipDom }, async () => {
  const meanings = {
    400: 'request rejected', 401: 'not authorized (check the API key)', 403: 'access refused by the provider',
    404: 'model or endpoint not found', 408: 'timed out', 429: 'rate limited by the provider', 500: 'provider error',
    502: 'provider error', 503: 'provider error', 504: 'timed out', 529: 'provider overloaded'
  }
  reset()
  const errors = Object.fromEntries(Object.keys(meanings).map(code => [`RuntimeError:${code}`, 1]))
  Object.assign(errors, { 'RuntimeError:418': 2, TimeoutError: 4 })
  Object.assign(state.fixtures.status.lanes.import, { errors, retrying: 3, most_failures: 4 })
  const view = await mount(route().render())
  await click(buttonWith(view.container, 'Error details'))
  const text = view.container.textContent
  for (const [code, meaning] of Object.entries(meanings)) assert.ok(text.includes(`RuntimeError · HTTP ${code} (${meaning}) ×1`), code)
  assert.ok(text.includes('RuntimeError · HTTP 418 ×2') && !text.includes('HTTP 418 ('))
  assert.ok(text.includes('TimeoutError ×4'))
  assert.match(text, /Some have failed up to 4 times in a row/)
  assert.doesNotMatch(text, /Each delayed summary has failed once/)
  await view.unmount()
})

test('Retry now posts to /retry and tells the user what happened, in fixed words', { skip: skipDom }, async () => {
  const answers = []
  const run = await boot(async (p, o) => (p === '/retry' ? answers.shift() : { ok: false, error: 'unavailable' }))
  const cases = [
    [CONSTRUCTED.retry_ok, 'Retrying 3 summaries now'],
    [CONSTRUCTED.retry_nothing, 'Nothing to retry'],
    [FIXTURES.progress.retry_not_running, 'Retry now needs Hermes running here; it retries automatically in 58 min'],
    [{ ok: false, error: 'storage_refused' }, "Retry was refused: Ariadne's storage folder failed its checks."],
    [{ ok: false, error: 'unavailable' }, "Couldn't ask for a retry. It retries automatically."],
    [{ ok: false, error: 'something /home/x/secret.db' }, 'Retry did not work. It retries automatically.']
  ]
  for (const [answer, expected] of cases) {
    reset()
    answers.push(answer)
    const before = run.calls.length
    const view = await mount(route().render())
    await click(buttonWith(view.container, 'Retry now') ?? buttonWith(view.container, 'Retrying…'))
    assert.ok(view.container.textContent.includes(expected), expected)
    assert.ok(!view.container.textContent.includes('secret'))
    assert.deepEqual(run.calls.slice(before).at(-1), ['/retry', { method: 'POST', body: {} }])
    assert.equal(state.refetched > 0, answer.ok === true, 'a successful retry refreshes the status')
    await view.unmount()
  }
})

test('Retry now when the retry is overdue and Hermes is not running says what it waits for', { skip: skipDom }, async () => {
  await boot(async () => FIXTURES.progress.retry_not_running)
  reset()
  setRetry(0, NOW - 90)
  const view = await mount(route().render())
  await click(buttonWith(view.container, 'Retry now'))
  assert.ok(
    view.container.textContent.includes(
      `Retry now needs Hermes running here; the next automatic retry was due at ${clock(NOW - 90)} · waiting for Hermes to resume building`
    )
  )
  assert.doesNotMatch(view.container.textContent, /shortly|in 0 s/)
  await view.unmount()
  reset()
  setRetry(2 * 3600 + 5 * 60, NOW + 2 * 3600 + 5 * 60)
  const later = await mount(route().render())
  await click(buttonWith(later.container, 'Retry now'))
  assert.ok(later.container.textContent.includes(`it retries automatically in 2 h 5 min (at ${clock(NOW + 2 * 3600 + 5 * 60)})`))
  await later.unmount()
})

test('Retry now is busy while it runs, cannot be clicked twice, then says what the status shows', { skip: skipDom }, async () => {
  let release = null
  const run = await boot(
    (p, o) => new Promise(resolve => (release = () => resolve(CONSTRUCTED.retry_ok)))
  )
  reset()
  const view = await mount(route().render())
  const retried = () => run.calls.filter(c => Array.isArray(c) && c[0] === '/retry').length
  const pressRetry = () => click(buttonWith(view.container, 'Retry now') ?? buttonWith(view.container, 'Retrying…'))
  await pressRetry()
  const busy = buttonWith(view.container, 'Retrying…')
  assert.ok(busy && busy.disabled, 'busy while the POST is in flight')
  await pressRetry()
  assert.equal(retried(), 1, 'no second POST while one is in flight')
  await act(async () => release())
  // the POST is answered: the status is watched, the button stays busy
  assert.match(view.container.textContent, /Retrying 3 summaries now/)
  assert.ok(buttonWith(view.container, 'Retrying…').disabled)
  assert.ok(state.refetched > 0)
  await pressRetry()
  assert.equal(retried(), 1)

  // a builder starts asking, then nothing is asked any more and nothing is delayed
  const lanes = lanesOf()
  Object.assign(state.fixtures.status.lanes.import, { asking: 1, retrying: 3 })
  await view.rerender()
  assert.match(view.container.textContent, /Retrying 3 summaries now/, 'still asking: no outcome yet')
  for (const lane of lanes) Object.assign(lane, { asking: 0, retrying: 0, waiting: 0, errors: {}, up_to_date: true, messages_built: lane.messages })
  await view.rerender()
  // the status only shows that nothing is failing now: never a claim that everything is summarized
  assert.match(view.container.textContent, /Retried 3 — none failing now/)
  assert.doesNotMatch(view.container.textContent, /all summarized|Retrying…|Retry now/)
  await view.unmount()
  assert.equal(atomOf('retry').get(), null, 'a finished outcome is not shown again on the next visit')
})

test('Retry now reports how many are still failing once the builder is idle, never more than it retried', { skip: skipDom }, async () => {
  await boot(async () => CONSTRUCTED.retry_ok)
  for (const [failing, shown] of [[1, 1], [5, 3]]) {
    reset()
    const view = await mount(route().render())
    await click(buttonWith(view.container, 'Retry now'))
    Object.assign(state.fixtures.status.lanes.import, { asking: 1 })
    await view.rerender()
    Object.assign(state.fixtures.status.lanes.import, { asking: 0, retrying: failing })
    await view.rerender()
    assert.ok(view.container.textContent.includes(`Retried 3 — ${shown} still failing`), `${failing}`)
    assert.doesNotMatch(view.container.textContent, /still working|none failing/)
    assert.ok(buttonWith(view.container, 'Retry now'), 'the button comes back while something is delayed')
    await view.unmount()
  }
})

test('Retry now after two minutes without a settled status says it is still working', { skip: skipDom }, async () => {
  await boot(async () => CONSTRUCTED.retry_ok)
  // never saw the builder ask: the status cannot show that the work settled
  reset()
  const view = await mount(route().render())
  mock.timers.enable({ apis: ['setTimeout'] })
  try {
    await click(buttonWith(view.container, 'Retry now'))
    assert.match(view.container.textContent, /Retrying 3 summaries now/)
    await act(async () => mock.timers.tick(119_000))
    assert.match(view.container.textContent, /Retrying 3 summaries now/, 'still watching before two minutes')
    await act(async () => mock.timers.tick(1_000))
  } finally {
    mock.timers.reset()
  }
  assert.match(view.container.textContent, /Retried 3 — still working; it continues in the background/)
  assert.doesNotMatch(view.container.textContent, /still failing|none failing|all summarized/)
  assert.ok(buttonWith(view.container, 'Retry now'), 'the delayed ones can be retried again')
  await view.unmount()

  // saw the builder ask, and it is still asking when the time is up
  reset()
  const busy = await mount(route().render())
  mock.timers.enable({ apis: ['setTimeout'] })
  try {
    await click(buttonWith(busy.container, 'Retry now'))
    Object.assign(state.fixtures.status.lanes.import, { asking: 1 })
    await busy.rerender()
    await act(async () => mock.timers.tick(120_000))
  } finally {
    mock.timers.reset()
  }
  assert.match(busy.container.textContent, /Retried 3 — still working; it continues in the background/)
  await busy.unmount()
})

test('a group quotes its first message once: children starting with the same message do not repeat it', { skip: skipDom }, async () => {
  reset()
  const view = await mount(route().render())
  await click(items(view.container)[0]) // opens 0+128; 0+64 starts with the same message, 64+64 does not
  const [parent, same, other] = items(view.container).map(r => r.textContent)
  const quote = '(old export 0) question 0 about sourdough'
  assert.ok(parent.includes(quote))
  assert.ok(!same.includes(quote) && same.endsWith('Expand to browse'), same)
  assert.ok(other.includes('(old export 8) question 0 about a SQL query'), other)
  await view.unmount()
  // constructed: a one-message line under a group quoting it still shows its own text
  reset()
  Object.assign(state.fixtures.roots.lines[0], { n: 2 })
  state.fixtures.children_0_2.lines[0].preview = structuredClone(state.fixtures.roots.lines[0].preview)
  Object.assign(state.fixtures.children_0_2.lines[0], { text: null, state: 'waiting' })
  const small = await mount(route().render())
  await click(items(small.container)[0])
  assert.ok(items(small.container)[1].textContent.includes(quote), items(small.container)[1].textContent)
  await small.unmount()
})

test('the tree is walkable with the arrow keys, Home and End', { skip: skipDom }, async () => {
  reset()
  const view = await mount(route().render())
  const rows = () => items(view.container)
  assert.deepEqual(rows().map(r => r.getAttribute('tabindex')), ['0', '-1', '-1', '-1'], 'one tab stop')
  await act(async () => void rows()[0].focus())
  await press(rows()[0], 'ArrowRight') // opens 0+128 and loads its children
  assert.equal(rows()[0].getAttribute('aria-expanded'), 'true')
  assert.equal(rows().length, 6)
  await press(rows()[0], 'ArrowRight') // moves to the first child
  assert.equal(document.activeElement, rows()[1])
  assert.equal(rows()[1].getAttribute('tabindex'), '0', 'the focused row is the tab stop')
  await press(rows()[1], 'ArrowDown')
  assert.equal(document.activeElement, rows()[2])
  await press(rows()[2], 'ArrowUp')
  await press(rows()[1], 'ArrowLeft') // a closed row: back to its parent
  assert.equal(document.activeElement, rows()[0])
  await press(rows()[0], 'ArrowLeft') // an open row: collapse
  assert.equal(rows()[0].getAttribute('aria-expanded'), 'false')
  assert.equal(rows().length, 4)
  await press(rows()[0], 'End')
  assert.equal(document.activeElement, rows().at(-1))
  await press(rows().at(-1), 'Home')
  assert.equal(document.activeElement, rows()[0])
  assert.match(view.container.querySelector('nav').textContent, /0\+128/)
  await view.unmount()
})

test('activating a one-message row (a click) opens the reader; the breadcrumb and Collapse all work', { skip: skipDom }, async () => {
  reset()
  FOCUS().set({ id: 0, n: 2, seq: 9 })
  const view = await mount(route().render())
  const leaves = () => items(view.container).filter(r => r.getAttribute('aria-expanded') === null)
  assert.ok(leaves().length >= 2)
  await click(leaves()[0]) // the row is a button: a click is its activation (the fake DOM does not turn Enter into one)
  assert.equal(atomOf('reader').get(), 0)
  assert.match(view.container.querySelector('section').textContent, /Sourdough starter that will not rise/)
  await click(buttonWith(view.container, 'Close'))
  assert.equal(view.container.querySelector('section'), null)
  // a breadcrumb entry opens the way to that line only
  await click(buttonWith(view.container.querySelector('nav'), '0+32'))
  assert.equal(items(view.container).filter(r => r.getAttribute('aria-level') === '4').length, 2)
  await click(buttonWith(view.container, 'Collapse all'))
  assert.equal(items(view.container).length, 4)
  assert.equal(FOCUS().get(), null)
  await view.unmount()
})

test('the id of the row under the pointer or focus turns into a copy button', { skip: skipDom }, async () => {
  reset()
  const view = await mount(route().render())
  assert.equal(view.container.querySelectorAll('[data-sdk="CopyButton"]').length, 0)
  const row = items(view.container)[1].parentElement
  await fire(row, new window.MouseEvent('mouseover', { bubbles: true }))
  await act(async () => void items(view.container)[1].focus())
  const copy = view.container.querySelector('[data-sdk="CopyButton"]')
  assert.equal(copy.getAttribute('data-copy'), '128+64')
  assert.equal(copy.getAttribute('aria-label'), 'Copy id 128+64')
  await view.unmount()
})

test('search: type, Enter, results open the original, clear and Escape reset, older results load', { skip: skipDom }, async () => {
  reset()
  const view = await mount(route().render())
  const input = view.container.querySelector('input')
  await typeInto(input, 'train')
  await press(input, 'Enter')
  assert.equal(atomOf('search').get(), 'train')
  assert.match(view.container.textContent, /3\+ matches/)
  await click(buttonWith(view.container, 'Older results'))
  assert.match(view.container.textContent, /older hit: a week of train travel/)
  assert.match(view.container.textContent, /4 matches/)
  assert.doesNotMatch(view.container.textContent, /3\+ matches/)
  // a hit opens the original, whatever state its summary is in
  const hit = [...view.container.querySelectorAll('button[title="Open this message"]')].find(b => b.textContent.includes('turn 4'))
  await click(hit)
  assert.equal(atomOf('reader').get(), 204)
  assert.equal(FOCUS().get().id, 204)
  assert.equal(state.navigated.at(-1), '/ariadne-memory')
  await click(buttonWith(view.container, 'Clear search'))
  assert.equal(atomOf('search').get(), '')
  assert.equal(input.value, '')
  await typeInto(input, 'again')
  await press(input, 'Escape')
  assert.equal(input.value, '')
  await view.unmount()
})

test('no toast while the page is mounted, one after it is closed', { skip: skipDom }, async () => {
  const queue = [importStatus(3, 6), importStatus(6, 6), importStatus(3, 6), importStatus(6, 6)]
  await boot(async () => queue.shift())
  reset()
  const view = await mount(route().render())
  assert.equal(atomOf('onPage').get(), true)
  const query = state.queries.find(q => q.queryKey[1] === 'status').queryFn
  const poll = () => act(async () => void (await query()))
  await poll()
  await poll()
  assert.equal(state.notified.length, 0)
  await view.unmount()
  assert.equal(atomOf('onPage').get(), false)
  await poll()
  await poll()
  assert.equal(state.notified.length, 1)
})

test('the reader steps with the buttons and with ↑ ↓ / k j while it has focus, and stays focused', { skip: skipDom }, async () => {
  reset()
  atomOf('reader').set(1)
  const view = await mount(route().render())
  const section = () => view.container.querySelector('section')
  const titleOf = () => section().textContent
  assert.match(titleOf(), /answer 0 on sourdough starter/)
  const original = section()
  await act(async () => void original.focus())
  assert.equal(document.activeElement, original, 'the reader can take focus')
  await press(original, 'ArrowUp')
  assert.equal(atomOf('reader').get(), 0)
  assert.match(titleOf(), /question 0 about sourdough/)
  assert.equal(section(), original, 'the same panel keeps focus while the message changes')
  assert.equal(document.activeElement, original)
  await press(original, 'ArrowUp') // the first message: nowhere to go
  assert.equal(atomOf('reader').get(), 0)
  await press(original, 'j')
  assert.equal(atomOf('reader').get(), 1)
  await press(original, 'k')
  assert.equal(atomOf('reader').get(), 0)
  await press(original, 'ArrowDown')
  assert.equal(atomOf('reader').get(), 1)
  // a modifier key is not a step
  await fire(original, new window.KeyboardEvent('keydown', { bubbles: true, cancelable: true, key: 'ArrowUp', metaKey: true }))
  assert.equal(atomOf('reader').get(), 1)
  // the buttons do the same
  await click(buttonWith(section(), '↑ Previous'))
  assert.equal(atomOf('reader').get(), 0)
  assert.ok(buttonWith(section(), '↑ Previous').disabled)
  await click(buttonWith(section(), 'Next ↓'))
  assert.equal(atomOf('reader').get(), 1)
  await view.unmount()
})

// -- CodeRabbit round: kept answers, search paging, tab stop ------------------

test('the reader keeps its last answer only for the same message, never for another one', { skip: skipDom }, async () => {
  reset()
  atomOf('reader').set(1)
  const view = await mount(route().render())
  const section = () => view.container.querySelector('section')
  const original = section()
  await act(async () => void original.focus())
  assert.match(section().textContent, /answer 0 on sourdough starter/)
  assert.ok(!buttonWith(section(), '↑ Previous').disabled && !buttonWith(section(), 'Next ↓').disabled)
  // the same message while the backend stops answering: its last answer stays
  state.fixtures.message_1 = { ok: false, error: 'unreachable' }
  await view.rerender()
  assert.match(section().textContent, /answer 0 on sourdough starter/, 'same key: kept')
  assert.ok(!buttonWith(section(), 'Next ↓').disabled)
  // another message that cannot be read: nothing of message 1, no neighbours from it
  state.fixtures.message_0 = { ok: false, error: 'unreachable' }
  await press(original, 'ArrowUp')
  assert.equal(atomOf('reader').get(), 0)
  assert.equal(section(), original, 'the panel stays mounted')
  assert.equal(document.activeElement, original, 'and focused')
  assert.match(section().textContent, /backend does not answer/)
  assert.doesNotMatch(section().textContent, /answer 0 on sourdough|question 0 about sourdough/)
  assert.ok(buttonWith(section(), '↑ Previous').disabled && buttonWith(section(), 'Next ↓').disabled, 'neighbours of message 1 are not offered')
  await press(original, 'ArrowDown')
  assert.equal(atomOf('reader').get(), 0, 'no stepping on neighbours that belong to another message')
  await view.unmount()
})

test('search: an empty page with more to search is not "no matches"; only the last empty page is', { skip: skipDom }, async () => {
  reset()
  // constructed: the first page searched 20 messages and found none, an older page remains
  state.fixtures.search_train = { ok: true, query: 'train', results: [], truncated: true, next_cursor: '[100, "train"]', restricted_skipped: 0 }
  state.fixtures.search_older = { ok: true, query: 'train', results: [], truncated: false, next_cursor: null, restricted_skipped: 0 }
  atomOf('search').set('train')
  const view = await mount(route().render())
  let text = view.container.textContent
  assert.match(text, /No matches in the latest messages searched so far/)
  assert.ok(buttonWith(view.container, 'Older results'))
  assert.doesNotMatch(text, /No matching messages/)
  assert.doesNotMatch(text, /\d+\+? match/, 'no count line for zero hits')
  // the older page has none either and nothing is left: now it is final
  await click(buttonWith(view.container, 'Older results'))
  text = view.container.textContent
  assert.match(text, /No matching messages\. Search is exact and case-sensitive\./)
  assert.doesNotMatch(text, /so far/)
  assert.equal(buttonWith(view.container, 'Older results'), undefined)
  assert.doesNotMatch(text, /\d+\+? match/)
  await view.unmount()

  // the older page finds one: the count is of what was found, and the first page says nothing more
  reset()
  state.fixtures.search_train = { ok: true, query: 'train', results: [], truncated: true, next_cursor: '[100, "train"]', restricted_skipped: 0 }
  atomOf('search').set('train')
  const found = await mount(route().render())
  await click(buttonWith(found.container, 'Older results'))
  text = found.container.textContent
  assert.match(text, /older hit: a week of train travel/)
  assert.match(text, /1 match(?!es)/)
  assert.doesNotMatch(text, /No matching messages|so far/)
  await found.unmount()
})

test('exactly one row is the tab stop after Collapse all, a breadcrumb jump or a refresh that drops the focused row', { skip: skipDom }, async () => {
  const stops = view => items(view.container).filter(r => r.getAttribute('tabindex') === '0')
  const keys = view => stops(view).map(r => r.parentElement.textContent.match(/\d+\+\d+$/)?.[0])

  // Collapse all while a child holds the tab stop
  reset()
  const view = await mount(route().render())
  await act(async () => void items(view.container)[0].focus())
  await press(items(view.container)[0], 'ArrowRight')
  await press(items(view.container)[0], 'ArrowRight')
  assert.deepEqual(keys(view), ['0+64'], 'a child is the tab stop')
  await click(buttonWith(view.container, 'Collapse all'))
  assert.equal(items(view.container).length, 4)
  assert.deepEqual(keys(view), ['0+128'], 'the first root is reachable again')
  await view.unmount()

  // a breadcrumb jump closes the row that held the tab stop
  reset()
  FOCUS().set({ id: 0, n: 4, seq: 11 })
  const jump = await mount(route().render())
  const child = items(jump.container).find(r => r.parentElement.textContent.endsWith('0+2'))
  await act(async () => void child.focus())
  assert.deepEqual(keys(jump), ['0+2'])
  await click(buttonWith(jump.container.querySelector('nav'), '0+32'))
  assert.equal(stops(jump).length, 1)
  assert.ok(!items(jump.container).some(r => r.parentElement.textContent.endsWith('0+2')), 'the focused row is gone')
  assert.equal(keys(jump)[0], '0+128', 'the first root takes the tab stop')
  await jump.unmount()

  // a roots refresh without the focused row
  reset()
  const refreshed = await mount(route().render())
  await act(async () => void items(refreshed.container)[1].focus())
  assert.deepEqual(keys(refreshed), ['128+64'])
  state.fixtures.roots.lines = state.fixtures.roots.lines.filter(l => l.id !== 128)
  await refreshed.rerender()
  assert.equal(items(refreshed.container).length, 3)
  assert.deepEqual(keys(refreshed), ['0+128'])
  await refreshed.unmount()
})
