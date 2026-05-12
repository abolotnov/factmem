import asyncio
from mcp import ClientSession
from mcp.client.stdio import stdio_client, StdioServerParameters


async def main():
    params = StdioServerParameters(
        command="uv",
        args=["run", "factmem-mcp", "--snapshot-dir", "/path/to/snapshot_id=bench"],
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()

            # list tools
            tools = await session.list_tools()
            for t in tools.tools:
                print(f"{t.name}: {t.description}")

            # call a tool
            result = await session.call_tool("resolve_entity", {"query": "MyClass"})
            print(result.content[0].text)


asyncio.run(main())
