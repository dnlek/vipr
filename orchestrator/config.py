import os

# Model configuration
MODEL: str = os.getenv("MODEL", "llama3")
OLLAMA_HOST: str = os.getenv("OLLAMA_HOST", "http://localhost:11434")

# Context window configuration
NUM_CTX: int = 32768
