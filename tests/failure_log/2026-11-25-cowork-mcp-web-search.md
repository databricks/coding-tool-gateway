- date: 2026-11-25
- test: Cowork MCP web search
- kind: test bug
- PR: #1830

Job 138979586570, artifact 14991699636: the MCP result included a PDF URL but the assistant answered the site root. Job 139009092085, artifact 14996366533: the assistant chose native WebSearch instead of the connected MCP tool. The prompt requests a result URL with its path and query, and the MCP task temporarily disables only native WebSearch via Desktop's managed configuration, restoring the profile after the task. Main's URL comparison permits omission of `utm_source` while retaining other query parameters and fragments. macOS job 139026402209 (artifact 14998607906, tool ID `toolu_01GGPuUFYtvKjtFJpYwPsitF`) and Windows job 139026402200 (artifact 14998112776, tool ID `toolu_01MC1gyZyfgu7NcHiKBsqbfx`) each passed with a matching MCP result and zero native WebSearch calls.
