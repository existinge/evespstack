from myapp import db


def handler():
    return db.fetch()
