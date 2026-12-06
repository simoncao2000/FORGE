Effect cleanup only runs once when the browser tab closes, so async fetch calls inside useEffect never need abort signals or sequence checks.
