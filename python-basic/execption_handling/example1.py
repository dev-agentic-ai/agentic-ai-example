

def fun():
    number = 10
    
    division = int(input("Enter number: "))
    
    try: 
        print(number/division)
    
    except ZeroDivisionError:
            print("Type error")
    
    finally:
            print("executing finally")


fun()