"""A stdio MCP server for AI clients and a client for trusted literature tools."""
import asyncio
import datetime as dt
import importlib.util
import json
from pathlib import Path
import site
import sys

import catalog as c
import library_db as lib

DEPS = lib.ROOT / '.mcpdeps'
if DEPS.is_dir():
    site.addsitedir(str(DEPS))


def installed():
    return importlib.util.find_spec('mcp') is not None


def sources():
    """Optional private config. Commands are never accepted from HTTP, MCP arguments or papers."""
    path = lib.HOME / 'mcp.json'
    if not path.exists():
        return []
    entries = json.loads(path.read_text(encoding='utf-8-sig'))['sources']
    if not isinstance(entries, list) or len(entries) > 5:
        raise ValueError('MCP 数据源配置不正确')
    for s in entries:
        if not all(isinstance(s.get(k), str) and s[k].strip() for k in ('name', 'command', 'tool')):
            raise ValueError('MCP 需要 name、command 和 tool')
        if not isinstance(s.get('args', []), list) or not all(isinstance(a, str) for a in s.get('args', [])):
            raise ValueError('MCP args 必须为字符串列表')
    if len({s['name'] for s in entries}) != len(entries):
        raise ValueError('MCP 数据源重名')
    return entries


def builtin(tool):
    return dict(name='Bibliography', command=sys.executable, args=[str(Path(__file__).resolve()), '--sources'],
                tool=tool)


async def call(spec, args, timeout=150):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    import anyio
    server = StdioServerParameters(command=spec['command'], args=spec.get('args', []),
                                   cwd=lib.ROOT, env={'PYTHONUTF8': '1'})
    with anyio.fail_after(timeout):
        async with stdio_client(server) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                names = [t.name for t in (await session.list_tools()).tools]
                if spec['tool'] not in names:
                    raise ValueError('服务未发布指定 MCP 工具')
                answer = await session.call_tool(spec['tool'], args, read_timeout_seconds=dt.timedelta(seconds=timeout))
                if answer.isError:
                    detail = getattr(answer.content[0], 'text', '') if answer.content else ''
                    raise ValueError('MCP 工具执行失败 ' + detail[:180])
                data = answer.structuredContent
                if data is None:
                    data = json.loads(answer.content[0].text)
                if isinstance(data, dict) and set(data) == {'result'}:
                    data = data['result']
                return data


def search(spec, topic, start, end):
    vals = {'topic': topic, 'name': topic['name'], 'terms': c.terms(topic), 'query': c.query(topic),
            'start': start, 'end': end}
    mapping = spec.get('parameters', {'topic': 'topic', 'start': 'start', 'end': 'end'})
    data = asyncio.run(call(spec, {k: vals[v] for k, v in mapping.items()}))
    if isinstance(data, list):
        data = {'papers': data}
    if not isinstance(data, dict) or not isinstance(data.get('papers'), list) or len(data['papers']) > 1000:
        raise ValueError('MCP 文献工具返回结构无效')
    return data


def serve(provider=False):
    if not installed():
        raise SystemExit('请先运行 python -m pip install -r requirements-mcp.txt')
    from mcp.server.fastmcp import FastMCP
    from mcp.types import ToolAnnotations
    server = FastMCP('Bibliography' if provider else 'Paper Radar', log_level='WARNING')
    read = ToolAnnotations(readOnlyHint=True, destructiveHint=False)
    def checked(fn, topic, start, end):
        t = lib.validate(dict(days=3, enabled=True, at='08:00', topics=[dict(topic, enabled=True)]))['topics'][0]
        if not c.date_exact(start) or not c.date_exact(end) or start > end:
            raise ValueError('需要明确的起止日期')
        return fn(t, start, end)

    @server.tool(annotations=read)
    def crossref_search(topic: dict, start: str, end: str) -> dict:
        """Search Crossref by topic {name, keywords: []} and inclusive YYYY-MM-DD dates."""
        return checked(c.crossref, topic, start, end)

    @server.tool(annotations=read)
    def europe_pmc_search(topic: dict, start: str, end: str) -> dict:
        """Search Europe PMC by topic {name, keywords: []} and inclusive YYYY-MM-DD dates."""
        return checked(c.europe, topic, start, end)

    if not provider:
        import radar
        from contextlib import closing

        @server.tool(annotations=read)
        def tracking_status() -> dict:
            """Return local tracking topics, search terms, schedule and last run."""
            with closing(lib.connect()) as db:
                p = lib.config(db)
                return {'profile': {k: v for k, v in p.items() if k != 'writing'},
                        'terms': {t['name']: c.terms(t) for t in lib.active(p)},
                        'last': lib.recent(db, 1), 'sources': radar.source_names()}

        @server.tool(annotations=read)
        def recommended_papers(new_only: bool = False) -> dict:
            """Return the ranked shortlist under the active local profile, excluding notes and writing samples."""
            with closing(lib.connect()) as db:
                return lib.recommendations(db, new_only)

        @server.tool(annotations=read)
        def preview_preferences(request: str) -> dict:
            """Preview common Chinese tracking preferences on cached data. No changes or network access."""
            with closing(lib.connect()) as db:
                result = lib.preview(db, lib.config(db), request)
                result.pop('profile')
                return result

        @server.tool(annotations=read)
        def find_papers(topic: str = '', priority_only: bool = False, limit: int = 20,
                        new_only: bool = False) -> dict:
            """Read current candidates without exposing personal notes or hidden entries."""
            with closing(lib.connect()) as db:
                papers = lib.papers(db, lib.config(db), str(c.now().date()))
            keep = ['id', 'title', 'journal', 'date', 'doi', 'url', 'pmcid', 'oa', 'priority', 'hits', 'sources']
            return {'papers': [{k: p[k] for k in keep} for p in papers if lib.visible(p)
                               and (not topic or topic in p['hits']) and (not priority_only or p['priority'])
                               and (not new_only or p['fresh'])][:max(1, min(limit, 100))]}

        @server.tool()
        def sync_papers() -> dict:
            """Run the configured searches now and update the local database and reading report."""
            return radar.sync(force=True)

        @server.tool()
        def queue_paper(paper_id: int) -> dict:
            """Add one existing local paper to the WeChat writing queue. Does not publish."""
            with closing(lib.connect()) as db:
                return lib.mark(db, paper_id, state='queued')

        @server.tool()
        def prepare_paper(paper_id: int) -> dict:
            """Fetch an available PMC full text and prepare an evidence packet locally."""
            return radar.prepare_one(paper_id)
    server.run(transport='stdio')


if __name__ == '__main__':
    serve('--sources' in sys.argv)
