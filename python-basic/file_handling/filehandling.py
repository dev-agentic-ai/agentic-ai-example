
with open("python-basic/assignment.py", "r") as fileObject:
    print(fileObject.read())


with open("python-basic/data.txt", "w") as fileObject:
    print(fileObject.write("hello this is new file"))


with open("python-basic/data.txt", "a") as fileObject:
    print(fileObject.write("\nhello this is new file"))




