class Step:
    """Simple step representation"""

    def __init__(this, id: int, description: str, done: bool = False):
        this.id = id
        this.description = description
        this.done = done

    def dict(this):
        return {"id": this.id, "description": this.description, "done": this.done}
