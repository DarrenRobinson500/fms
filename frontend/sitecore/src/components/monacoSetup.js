// Monaco, bundled with the app rather than fetched from a CDN at run time: a site's FMS may have no internet.
// Only the editor core and YAML are loaded (not Monaco's other languages), with monaco-yaml for suggestions
// and hover help from each kind's JSON schema. It only suggests: the server's checks are what mark problems,
// so nothing is marked twice.
import { loader } from '@monaco-editor/react'
import * as monaco from 'monaco-editor/esm/vs/editor/edcore.main.js'
import 'monaco-editor/esm/vs/basic-languages/yaml/yaml.contribution.js'
import EditorWorker from 'monaco-editor/esm/vs/editor/editor.worker.js?worker'
import { configureMonacoYaml } from 'monaco-yaml'
import YamlWorker from 'monaco-yaml/yaml.worker.js?worker'

self.MonacoEnvironment = { getWorker: (_id, label) => (label === 'yaml' ? new YamlWorker() : new EditorWorker()) }
loader.config({ monaco })

const yaml = configureMonacoYaml(monaco, { enableSchemaRequest: false, validate: false, completion: true, hover: true,
  format: false, schemas: [] })
const schemas = new Map()   // model URI -> schema

// The schema for one editor's text (its model's URI), or none.
export function setSchema(uri, schema) {
  if (schema) schemas.set(uri, schema)
  else schemas.delete(uri)
  yaml.update({ schemas: [...schemas].map(([u, s]) => ({ uri: `fms-schema://${encodeURIComponent(u)}`, fileMatch: [u], schema: s })) })
}
