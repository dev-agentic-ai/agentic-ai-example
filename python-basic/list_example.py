

names = ["Biru", 'saatvik', 'Advik', 'Sanjay', 'Harsh', 'Swara']
names.append("ADV")

print(names)
i = 0;
while(len(names)>i):
    print(names[i])
    i+=1


print(names[-1])


diff_dt_list = [1, "Biru", True, 1.001]

# c = (ch for item in diff_dt_list)

print(diff_dt_list)

diff_dt_list[0] = 10

diff_dt_list.insert(1, "Pay bills") 

print(diff_dt_list)
