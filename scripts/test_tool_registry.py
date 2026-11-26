from app.services.tool_registry import (
    get_tool,
    list_tools,
)


def main():
    print("=" * 80)
    print("REGISTERED TOOLS")
    print("=" * 80)

    tools = list_tools()

    if not tools:
        print("\nNo tools are registered.")
        return

    for tool in tools:
        print("\nName:")
        print(tool.name)

        print("\nDescription:")
        print(tool.description)

        print("\nRequired parameters:")
        print(tool.required_parameters)

    print("\n" + "=" * 80)
    print("LOOKUP TEST")
    print("=" * 80)

    tool = get_tool("get_order_status")

    if tool:
        print("Tool found:", tool.name)
    else:
        print("Tool not found.")


if __name__ == "__main__":
    main()