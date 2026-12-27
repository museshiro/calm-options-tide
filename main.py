#!/usr/bin/env python3
"""Sandbox entrypoint: copy the bind receipt to /output."""
import os
import shutil


def main():
    os.makedirs("/output", exist_ok=True)
    shutil.copyfile("PREDICTED.json", "/output/PREDICTED.json")
    print("PREDICTED.json copied to /output")


if __name__ == "__main__":
    main()
