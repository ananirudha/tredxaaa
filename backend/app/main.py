from fastapi import FastAPI


def create_app() -> FastAPI:
    return FastAPI(title="Tradexa API")


app = create_app()
