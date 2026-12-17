# Two MCP layers: primitive tools and asset requests

The pitch wants any MCP client to get a file from one prompt, but also wants tools small enough for a model to use well. We expose both as separate layers: a Blender server with only primitive tools, and the LangGraph build loop wrapped as a second server exposing a single asset-request tool. Merging them would either hide the primitives from clients that want fine control or push the build loop onto every client.
